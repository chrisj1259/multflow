import AppKit
import SwiftUI

// MARK: - Script data

struct Shoot: Decodable, Identifiable {
    let start, end, count: Int
    let bytes: Int64
    let new_count: Int
    let new_bytes: Int64
    let projects: [String]
    var id: Int { start }
}

struct Card: Decodable {
    let path, name, id: String
    let saved: Bool
    let folder: String
    let count: Int
    let bytes: Int64
    let new_count: Int
    let new_bytes: Int64
    let other: [String: Int]
    let shoots: [Shoot]  // newest first
    let icon: String?
    var summary: String {
        guard let shoot = shoots.first(where: { $0.new_count > 0 }) else {
            return count == 0 ? "0 files" : "nothing new, all \(count) files are already in your projects"
        }
        // Only the newest shoot: a card that is never formatted would show thousands. The date says which one.
        let day = Date(timeIntervalSince1970: Double(shoot.start)).formatted(.dateTime.month(.abbreviated).day())
        return "\(shoot.new_count) new clip\(shoot.new_count == 1 ? "" : "s") from \(day), \(gigabytes(shoot.new_bytes))"
    }
}

struct OtherVolume: Decodable { let path, name, id: String; let icon: String? }
struct Device: Codable { var name, folder: String; var icon: String? = nil }

/// The behavior keys of config.json, always sent complete with their defaults.
struct Preferences: Codable, Equatable {
    var menu_icon = "always"      // always, needed
    var card_action = "notify"    // notify, import, none
    var notify_ready = true
    var shoot_gap_hours = 4
    var cache_new = true
    var reserve_gb = 30
    var slow_with_resolve = true
}

/// card-import.py --config: the settings alone, without looking at any drive.
struct Setup: Decodable {
    let folders, keep_local: [String]
    let devices: [String: Device]
    let settings: Preferences
}

/// resolve-proxy-sync.py --status-json
struct Overview: Decodable {
    struct Project: Decodable, Identifiable {
        let path, name, group: String  // group: the folders above it, "" at the top
        let active: Bool
        let clips, ready, files, local_files: Int
        let local_bytes, left_bytes: Int64
        var id: String { path }
    }
    struct Kept: Decodable { let name: String; let files, local_files: Int; let local_bytes: Int64 }
    let connected, mounted: Bool
    let projects: [Project]
    let keep: [Kept]
    let problems: [String]
    let waiting: Int  // files on this Mac still to upload
}
struct Upload: Decodable { let files: Int; let bytes: Int64 }

struct Snapshot: Decodable {
    var cards: [Card]
    let others: [OtherVolume]
    let folders: [String]
    let devices: [String: Device]
    let projects, finished, filled: [String]
    let share: String
    let upload: Upload
    let settings: Preferences?
    var unreadable: [String]? = nil  // drives macOS would not let the script read
}

struct ImportLine: Decodable {
    let done, total: Double?
    let file, result: String?
}

func gigabytes(_ bytes: Int64) -> String { String(format: "%.1f GB", Double(bytes) / 1e9) }
func counted(_ files: Int, _ bytes: Int64) -> String { "\(files) file\(files == 1 ? "" : "s"), \(gigabytes(bytes))" }

let shootDates: DateIntervalFormatter = {
    let format = DateIntervalFormatter()
    format.dateStyle = .medium
    format.timeStyle = .short
    return format
}()

// MARK: - Running the scripts

// Not DispatchQueue.main: these also have to run while a menu or modal alert is up.
func onMain(_ work: @escaping @MainActor () -> Void) {
    RunLoop.main.perform(inModes: [.common]) { MainActor.assumeIsolated(work) }
    CFRunLoopWakeUp(CFRunLoopGetMain())
}

@MainActor @discardableResult
func after(_ seconds: Double, repeats: Bool = false, _ work: @escaping @MainActor () -> Void) -> Timer {
    let timer = Timer(timeInterval: seconds, repeats: repeats) { _ in MainActor.assumeIsolated(work) }
    RunLoop.main.add(timer, forMode: .common)
    return timer
}

/// The two play shapes of multflow.icns in one color, in that icon's 512-point coordinates.
let logo = NSImage(size: NSSize(width: 20, height: 15), flipped: true) { _ in
    let scale = AffineTransform(scaleByX: 20 / 268, byY: 20 / 268)
    func triangle(_ left: CGFloat) -> NSBezierPath {
        let path = NSBezierPath()
        path.move(to: NSPoint(x: left, y: 177 - 155))
        path.line(to: NSPoint(x: left, y: 335 - 155))
        path.line(to: NSPoint(x: left + 128, y: 256 - 155))
        path.close()
        path.lineJoinStyle = .round
        path.transform(using: scale)
        return path
    }
    func draw(_ path: NSBezierPath, edge: CGFloat) {
        path.lineWidth = edge * 20 / 268
        path.fill()
        path.stroke()
    }
    NSColor.black.set()
    draw(triangle(22), edge: 40)
    NSGraphicsContext.current?.compositingOperation = .clear
    draw(triangle(118), edge: 76)
    NSGraphicsContext.current?.compositingOperation = .sourceOver
    draw(triangle(118), edge: 40)
    return true
}

struct ScriptResult {
    let status: Int32
    let out: Data
    let err: String
    var error: String? {
        if status == 0 { return nil }
        return err.isEmpty ? "The script stopped unexpectedly (\(status))." : err
    }
}

enum Script {
    static let directory = ProcessInfo.processInfo.environment["MULTFLOW_BIN"]
        ?? NSHomeDirectory() + "/.local/bin"
    static let sync = "resolve-proxy-sync.py"
    static let card = "card-import.py"

    @discardableResult
    static func run(_ script: String, _ arguments: [String], input: Data? = nil,
                    line: (@MainActor (Data) -> Void)? = nil,
                    done: @escaping @MainActor (ScriptResult) -> Void) -> Process {
        let process = Process(), out = Pipe(), err = Pipe(), stdin = Pipe()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        process.arguments = ["-I", directory + "/" + script] + arguments
        process.standardOutput = out
        process.standardError = err
        process.standardInput = stdin
        do { try process.run() } catch {
            let message = error.localizedDescription
            onMain { done(ScriptResult(status: -1, out: Data(), err: message)) }
            return process
        }
        let group = DispatchGroup()
        var errors = Data(), output = Data()
        DispatchQueue.global().async(group: group) { errors = err.fileHandleForReading.readDataToEndOfFile() }
        DispatchQueue.global().async(group: group) {
            var pending = Data()
            while true {
                let chunk = out.fileHandleForReading.availableData
                if chunk.isEmpty { break }
                guard let line else { output.append(chunk); continue }
                pending.append(chunk)
                while let end = pending.firstIndex(of: 10) {
                    let one = Data(pending[pending.startIndex..<end])
                    pending.removeSubrange(pending.startIndex...end)
                    onMain { line(one) }
                }
            }
            if let line, !pending.isEmpty { let rest = pending; onMain { line(rest) } }
        }
        DispatchQueue.global().async {
            if let input { try? stdin.fileHandleForWriting.write(contentsOf: input) }
            try? stdin.fileHandleForWriting.close()
        }
        DispatchQueue.global().async {
            process.waitUntilExit()
            group.wait()
            let text = String(decoding: errors.suffix(2000), as: UTF8.self)
                .trimmingCharacters(in: .whitespacesAndNewlines)
            let result = ScriptResult(status: process.terminationStatus, out: output, err: text)
            onMain { done(result) }
        }
        return process
    }

    static func cards(_ done: @escaping @MainActor (Snapshot?, String?) -> Void) {
        run(card, ["--cards"]) { result in
            if let error = result.error { return done(nil, error) }
            do { done(try JSONDecoder().decode(Snapshot.self, from: result.out), nil) }
            catch { done(nil, "Could not read the list of cards.") }
        }
    }

    static func setup(_ done: @escaping @MainActor (Setup?, String?) -> Void) { load(card, "--config", done) }
    static func connection(_ done: @escaping @MainActor (ConnectionState?, String?) -> Void) { load(card, "--connection", done) }
    static func folders(_ done: @escaping @MainActor (Folders?, String?) -> Void) { load(card, "--folders", done) }
    static func overview(_ done: @escaping @MainActor (Overview?, String?) -> Void) { load(sync, "--status-json", done) }

    private static func load<T: Decodable>(_ script: String, _ flag: String, _ done: @escaping @MainActor (T?, String?) -> Void) {
        run(script, [flag]) { result in
            if let error = result.error { return done(nil, error) }
            do { done(try JSONDecoder().decode(T.self, from: result.out), nil) }
            catch { done(nil, "multflow could not read its own answer. Install it again.") }
        }
    }

    static func save(_ settings: [String: Any], _ done: @escaping @MainActor (String?) -> Void) {
        let data = try? JSONSerialization.data(withJSONObject: settings)
        run(card, ["--settings"], input: data) { done($0.error) }
    }
}

func plain(_ devices: [String: Device]) -> [String: [String: String]] {
    devices.mapValues { device in
        var plain = ["name": device.name, "folder": device.folder]
        plain["icon"] = device.icon
        return plain
    }
}

// MARK: - What the panel and Projects say about a project

extension Overview.Project {
    var proxiesDone: Bool { ready >= clips }
    /// Fresh clips wait for proxies, but older shoots never get any: say what is true for both, without a stuck line.
    private var fullSizeOnly: Bool { clips > 0 && ready == 0 && left_bytes == 0 && active }
    var unfinished: Bool { !fullSizeOnly && (!proxiesDone || (active && left_bytes > 0)) }
    var progress: Double {
        if fullSizeOnly { return 1 }
        if !proxiesDone { return Double(ready) / Double(clips) }
        return unfinished ? Double(local_bytes) / Double(local_bytes + left_bytes) : 1
    }
    /// The panel has less room, so it leaves out "clips".
    func status(short: Bool = false) -> String {
        if fullSizeOnly { return "\(clips) clip\(clips == 1 ? "" : "s"), no proxies yet" }
        if !proxiesDone {
            return "\(ready) of \(clips) \(short ? "" : "clips ")ready"
        }
        if unfinished { return "Copying, \(gigabytes(left_bytes)) left" }
        return "\(clips) clip\(clips == 1 ? "" : "s") ready"
    }
}

// MARK: - Sample data for MULTFLOW_SNAPSHOT: made-up names only

enum Sample {
    static let camera = card("a6400", "mirrorless", new: 20, bytes: 500_000_000)
    static let action = card("Osmo Action 5", "action", new: 0, bytes: 0)

    static func card(_ name: String, _ icon: String, new: Int, bytes: Int64) -> Card {
        let shoot = Shoot(start: 1_797_000_000, end: 1_797_003_600, count: 20, bytes: 500_000_000,
                          new_count: new, new_bytes: bytes, projects: [])
        return Card(path: "/Volumes/\(name)", name: name, id: name, saved: true,
                    folder: name.lowercased().replacingOccurrences(of: " ", with: "") + "footage", count: 20,
                    bytes: 500_000_000, new_count: new, new_bytes: bytes, other: [:], shoots: [shoot], icon: icon)
    }

    static func snapshot(_ cards: [Card]) -> Snapshot {
        Snapshot(cards: cards, others: [], folders: ["music", "final"], devices: [:],
                 projects: ["projects/video/2026/Coast drive"], finished: [], filled: [], share: "/Volumes/ResolveMedia",
                 upload: Upload(files: 0, bytes: 0), settings: Preferences())
    }

    static func project(_ name: String, _ group: String, active: Bool, clips: Int = 40, ready: Int = 40,
                        gb: Double = 0) -> Overview.Project {
        Overview.Project(path: "\(group)/\(name)", name: name, group: group, active: active, clips: clips,
                         ready: ready, files: clips, local_files: clips, local_bytes: Int64(gb * 1e9), left_bytes: 0)
    }

    static func overview(panel: Bool = false, connected: Bool = true) -> Overview {
        var projects = [
            project("Coast drive", "2026", active: true, clips: 78, ready: 78, gb: 42.1),
            project("Harbor detail", "Cars", active: true, clips: 103, ready: 102, gb: 61.8),
            project("Night market", "2026", active: true, clips: 15, ready: 0, gb: 9.4),
            project("Test shoot", "2026", active: true, clips: 6, ready: 6, gb: 1.2),
        ]
        if panel { projects.remove(at: 2) }
        projects += [("Canyon run", "2026"), ("Studio reel", "2025"), ("Winter meet", "2026"),
                     ("Garage tour", "Cars"), ("Lake house", "2025")]
            .map { project($0.0, $0.1, active: false, clips: $0.0 == "Lake house" ? 0 : 40) }
        projects += (6...36).map { project("Archive \($0)", "2026", active: false) }
        return Overview(connected: connected, mounted: connected, projects: projects,
                        keep: [Overview.Kept(name: "Shared audio", files: 90, local_files: 90, local_bytes: 6_300_000_000)],
                        problems: [], waiting: 0)
    }
}
