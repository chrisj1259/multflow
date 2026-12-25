import AppKit
import SwiftUI

// MARK: - Import window

enum Choice: Equatable { case project(String), message(String) }

/// The project a picked folder stands for: the known project holding it, or else the folder itself.
/// Works on the text only, so the share is never touched.
func shootFolder(_ path: String, home: String, share: String, known: [String]) -> Choice {
    func split(_ path: String) -> [String] { path.split(separator: "/").map(String.init) }
    func starts(_ parts: [String], with prefix: [String]) -> Bool {
        parts.count >= prefix.count && zip(parts, prefix).allSatisfy { $0.lowercased() == $1.lowercased() }
    }
    let parts = split(path)
    for root in ["\(home)/ResolveLocal/projects/video", "/Volumes/\(share)/projects/video"].map(split)
    where starts(parts, with: root) {
        let picked = ["projects", "video"] + parts.dropFirst(root.count)
        let projects = known.map(split).filter { $0.count > 2 }
        if let holder = projects.filter({ starts(picked, with: $0) }).max(by: { $0.count < $1.count }) {
            return .project(holder.joined(separator: "/"))
        }
        if picked.count == 2 || projects.contains(where: { starts($0, with: picked) }) {
            return .message("Choose or create a folder inside it for this project.")
        }
        return .project(picked.joined(separator: "/"))
    }
    return .message("The folder must be inside ResolveLocal/projects/video, so it reaches the PC.")
}

@MainActor final class ImportModel: ObservableObject {
    let card: Card
    let data: Snapshot
    let choices: [String]  // recently used first
    private let home = ProcessInfo.processInfo.environment["HOME"] ?? NSHomeDirectory()
    private var isNew = false
    @Published private(set) var project = ""
    @Published private(set) var folderError: String?
    @Published var showOptions: Bool
    @Published var folder: String
    @Published var remember: Bool
    @Published var all = false {
        didSet { if !all { ticked.subtract(card.shoots.filter { $0.new_count == 0 }.map(\.id)) } }
    }
    @Published var ticked: Set<Int>
    @Published var starting = false
    @Published var error: String?
    var start: () -> Void = {}
    var cancel: () -> Void = {}

    init(card: Card, data: Snapshot) {
        self.card = card
        self.data = data
        // With nothing new ("Import again"), copy the latest shoot again rather than offer nothing.
        let again = card.new_count == 0 && card.count > 0
        folder = card.folder
        remember = !card.saved
        showOptions = !card.saved || again
        _all = Published(initialValue: again)
        ticked = Set((again ? card.shoots.first : card.shoots.first { $0.new_count > 0 }).map { [$0.id] } ?? [])
        let recent = Self.recent.filter(data.projects.contains)
        choices = recent + data.projects.filter { !recent.contains($0) }
            .sorted { $0.localizedStandardCompare($1) == .orderedAscending }
    }

    private static var recent: [String] { UserDefaults.standard.stringArray(forKey: "recentProjects") ?? [] }

    /// The path under projects/video.
    func title(_ project: String) -> String {
        project.split(separator: "/").dropFirst(2).joined(separator: " / ")
    }

    func select(_ path: String) {
        project = path
        isNew = hasNothing(path)
        folderError = nil
        // card-import.py refuses it too; say so before Import is pressed.
        error = isFinished ? "This project is finished. Open Projects and choose Cache for it first, or use a new name." : nil
    }

    var isFinished: Bool { data.finished.contains { $0.lowercased() == project.lowercased() } }

    func choose(_ path: String) {
        switch shootFolder(path, home: home, share: data.share, known: data.projects + data.finished) {
        case .project(let found): select(found)
        case .message(let text): (project, folderError, error) = ("", text, nil)  // never keep the shoot chosen before
        }
    }

    func browse() {
        let video = home + "/ResolveLocal/projects/video"
        let last = Self.recent.first?.split(separator: "/").dropFirst(2).dropLast().joined(separator: "/") ?? ""
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.canCreateDirectories = true
        panel.prompt = "Use Folder"
        panel.directoryURL = URL(fileURLWithPath: last.isEmpty ? video : "\(video)/\(last)", isDirectory: true)
        if panel.runModal() == .OK, let url = panel.url { choose(url.path) }
    }

    /// Whether the import will add the new-project folders, decided as card-import.py does.
    private func hasNothing(_ project: String) -> Bool {
        if (data.projects + data.finished + data.filled).contains(where: { $0.lowercased() == project.lowercased() }) {
            return false
        }
        var path = home + "/ResolveLocal"
        let parts = project.components(separatedBy: "/")
        for (index, part) in parts.enumerated() {
            path += "/" + part
            let type = (try? FileManager.default.attributesOfItem(atPath: path))?[.type] as? FileAttributeType
            if type == .typeSymbolicLink { return index < parts.count - 1 }  // never look through a link
        }
        return (try? FileManager.default.contentsOfDirectory(atPath: path))?.allSatisfy { $0.hasPrefix(".") } ?? true
    }

    var camera: String { folder.trimmingCharacters(in: .whitespaces) }
    var complete: Bool { !picked.isEmpty && !project.isEmpty && !isFinished && !camera.isEmpty }

    func selectable(_ shoot: Shoot) -> Bool { all || shoot.new_count > 0 }
    var picked: [Shoot] { card.shoots.filter { ticked.contains($0.id) && selectable($0) } }
    func tickAll() { ticked = Set(card.shoots.filter(selectable).map(\.id)) }
    var copying: Int { picked.reduce(0) { $0 + (all ? $1.count : $1.new_count) } }
    var willCopy: String { "Will copy " + counted(copying, picked.reduce(0) { $0 + (all ? $1.bytes : $1.new_bytes) }) }

    /// The folders this import creates or fills, inside the shoot folder. The camera's comes first.
    var preview: [String] {
        (camera.isEmpty ? [] : [camera]) + (isNew ? data.folders.filter { $0.lowercased() != camera.lowercased() } : [])
    }

    var request: Data? {
        let recent = [project] + Self.recent.filter { $0 != project }
        UserDefaults.standard.set(Array(recent.prefix(10)), forKey: "recentProjects")
        return try? JSONSerialization.data(withJSONObject: [
            "path": card.path, "id": card.id, "name": card.name, "folder": camera,
            "project": project, "remember": remember, "all": all,
            "shoots": picked.map { [$0.start, $0.end] },
        ] as [String: Any])
    }
}

/// "Dec 22, 2:10 to 5:42 PM". The year shows only when it is not this one.
func shootTime(_ start: Int, _ end: Int) -> String {
    let dates = [start, end].map { Date(timeIntervalSince1970: Double($0)) }
    let calendar = Calendar.current
    let days = dates.map { date in
        let day = Date.FormatStyle.dateTime.month(.abbreviated).day()
        return date.formatted(calendar.isDate(date, equalTo: Date(), toGranularity: .year) ? day : day.year())
    }
    var times = dates.map { $0.formatted(date: .omitted, time: .shortened) }
    guard calendar.isDate(dates[0], inSameDayAs: dates[1]) else {
        return "\(days[0]), \(times[0]) to \(days[1]), \(times[1])"
    }
    for half in [calendar.amSymbol, calendar.pmSymbol] where times.allSatisfy({ $0.hasSuffix(half) }) {
        times[0] = String(times[0].dropLast(half.count)).trimmingCharacters(in: .whitespaces)
    }
    return "\(days[0]), \(times[0]) to \(times[1])"
}

struct ImportView: View {
    @ObservedObject var model: ImportModel

    var skipped: String? {
        let parts = model.card.other.sorted { $0.key < $1.key }.map { "\($0.value) \($0.key.isEmpty ? "without an extension" : $0.key)" }
        return parts.isEmpty ? nil : "Won’t be copied: " + parts.joined(separator: ", ") + " files."
    }

    private func clips(_ count: Int) -> String { "\(count) clip\(count == 1 ? "" : "s")" }

    private var header: some View {
        HStack(spacing: 14) {
            DeviceTile(glyph: .device(model.card.icon), size: 52)
            VStack(alignment: .leading, spacing: 2) {
                Text(model.card.name).font(.system(size: 20, weight: .semibold)).lineLimit(1).truncationMode(.middle)
                Text(model.card.new_count > 0
                     ? model.card.summary
                     : model.card.summary.prefix(1).uppercased() + model.card.summary.dropFirst())
                    .foregroundStyle(Theme.quiet).fixedSize(horizontal: false, vertical: true)
            }
        }
        .accessibilityElement(children: .combine)
    }

    private func row(_ shoot: Shoot) -> some View {
        let dates = shootTime(shoot.start, shoot.end)
        let size = "\(clips(shoot.count)), \(gigabytes(shoot.bytes))"
        let there = shoot.count - shoot.new_count
        let place = shoot.projects.isEmpty ? "your projects" : shoot.projects.joined(separator: ", ")
        let already = there == 0 ? "" : "\(there) already in \(place)"
        let detail = there == 0 ? size : shoot.new_count == 0 ? "All \(already)" : "\(size) · \(already)"
        return Toggle(isOn: Binding(
            get: { model.ticked.contains(shoot.id) },
            set: { if $0 { model.ticked.insert(shoot.id) } else { model.ticked.remove(shoot.id) } }
        )) {
            VStack(alignment: .leading, spacing: 1) {
                Text(dates).fontWeight(.medium)
                Text(detail).font(.system(size: 12)).foregroundStyle(Theme.quiet)
            }
            .lineLimit(1).truncationMode(.middle)
        }
        .toggleStyle(Checkbox())
        .accessibilityLabel([dates, size, already].filter { !$0.isEmpty }.joined(separator: ", "))
        .help(already)
        .disabled(!model.selectable(shoot))
        .padding(.horizontal, 12)
        .frame(maxWidth: .infinity, minHeight: 55, maxHeight: 55, alignment: .leading)
    }

    private var shootList: some View {
        let count = CGFloat(model.card.shoots.count)
        let most: CGFloat = model.showOptions ? 2.5 : 3.5  // the half row shows there is more
        let every = model.picked.count == model.card.shoots.filter(model.selectable).count && !model.picked.isEmpty
        return VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("Shoots").fontWeight(.semibold).accessibilityAddTraits(.isHeader)
                Spacer()
                Button(every ? "Select none" : "Select all") { if every { model.ticked = [] } else { model.tickAll() } }
                    .buttonStyle(.plain).foregroundStyle(Theme.quiet)
                    .accessibilityLabel(every ? "Untick all shoots" : "Tick all shoots")
            }
            ScrollView {
                LazyVStack(spacing: 0) { ForEach(model.card.shoots) { row($0) } }
            }
            .frame(height: (count <= 3 && count <= most.rounded(.up) ? count : min(count, most)) * 55)
            .padding(.vertical, 4)
            .surface()
        }
    }

    private var projectMenu: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Project").fontWeight(.semibold).accessibilityAddTraits(.isHeader)
            Menu {
                ForEach(model.choices, id: \.self) { path in Button(model.title(path)) { model.select(path) } }
                if !model.choices.isEmpty { Divider() }
                Button("Choose or Create Folder…") { model.browse() }
            } label: {
                HStack {
                    Text(model.project.isEmpty ? "Choose a folder" : model.title(model.project))
                        .lineLimit(1).truncationMode(.middle)
                    Spacer()
                    Icon(.down, size: 16).foregroundStyle(Theme.quiet)
                }
                .padding(.horizontal, 10).frame(width: 412, height: 36)
                .background(Theme.raised, in: RoundedRectangle(cornerRadius: 8))
                .contentShape(Rectangle())
            }
            .darkMenu()
            .accessibilityLabel("Shoot folder")
            .accessibilityValue(model.project.isEmpty ? "none chosen" : model.title(model.project))
            if let error = model.folderError { message(error, Theme.danger) }
        }
    }

    private var tree: some View {
        let folders = model.preview
        let most: CGFloat = model.showOptions ? 4 : 6
        return ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                branch((model.project as NSString).lastPathComponent, Theme.text)
                ForEach(Array(folders.enumerated()), id: \.offset) { index, name in
                    let filled = index == 0 && !model.camera.isEmpty
                    branch(name, filled ? Theme.text : Theme.quiet, icon: filled ? Theme.accent : nil,
                           note: filled ? clips(model.copying) : nil)
                        .padding(.leading, 17)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .textSelection(.enabled)
        }
        .frame(height: min(CGFloat(folders.count + 1), most) * 24)
        .padding(.leading, 2)
        .accessibilityElement(children: .combine)
    }

    private func branch(_ name: String, _ color: Color, icon: Color? = nil, note: String? = nil) -> some View {
        HStack(spacing: 8) {
            Icon(.folder, size: 15).foregroundStyle(icon ?? color)
            Text(name).font(.system(size: 12, design: .monospaced)).lineLimit(1).truncationMode(.middle)
            if let note { Text(note).font(.system(size: 12)).padding(.leading, 4).fixedSize() }
        }
        .foregroundStyle(color)
        .frame(height: 24)
    }

    private var options: some View {
        VStack(alignment: .leading, spacing: 10) {
            Button { model.showOptions.toggle() } label: {
                HStack(spacing: 6) {
                    Icon(.chev, size: 14).rotationEffect(.degrees(model.showOptions ? 90 : 0))
                    Text("Options")
                }
                .foregroundStyle(Theme.quiet).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Options").accessibilityValue(model.showOptions ? "expanded" : "collapsed")
            if model.showOptions {
                HStack(spacing: 12) {
                    Text("Camera folder").accessibilityHidden(true)
                    TextField("Camera folder", text: $model.folder).field().accessibilityLabel("Camera folder")
                }
                Toggle(isOn: $model.remember) { option("Remember this device") }.toggleStyle(FlowToggle())
                if model.card.new_count < model.card.count {
                    Toggle(isOn: $model.all) { option("Also copy clips already in your projects") }
                        .toggleStyle(FlowToggle())
                }
            }
        }
    }

    private func option(_ title: String) -> some View { Text(title).frame(maxWidth: .infinity, alignment: .leading) }

    private func message(_ text: String, _ color: Color) -> some View {
        Text(text).foregroundStyle(color).textSelection(.enabled)
            .lineLimit(4).fixedSize(horizontal: false, vertical: true).help(text)  // the buttons stay on screen
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            Group {
                if !model.card.shoots.isEmpty { shootList.padding(.top, 22) }
                projectMenu.padding(.top, 22)
                if !model.project.isEmpty && !model.isFinished { tree.padding(.top, 14) }
                options.padding(.top, 14)
            }
            .disabled(model.starting)
            if let skipped { message(skipped, Theme.quiet).font(.system(size: 12)).padding(.top, 14) }
            if let error = model.error { message(error, Theme.danger).padding(.top, 12) }
            HStack(spacing: 8) {
                if model.starting {
                    ProgressView().controlSize(.small)
                    Text("Starting…").foregroundStyle(Theme.quiet)
                }
                Spacer()
                Button("Cancel") { model.cancel() }.buttonStyle(FlowButton()).keyboardShortcut(.cancelAction)
                Button(model.copying == 0 ? "Import" : "Import \(clips(model.copying))") { model.start() }
                    .buttonStyle(FlowButton(kind: .primary)).keyboardShortcut(.defaultAction)
                    .disabled(!model.complete || model.starting)
                    .help(model.willCopy)
            }
            .padding(.top, 20)
        }
        .padding(.horizontal, 24).padding(.top, 8).padding(.bottom, 24)
        .frame(width: 460)
        .themed()
    }
}

struct Checkbox: ToggleStyle {
    func makeBody(configuration: Configuration) -> some View {
        Button { configuration.isOn.toggle() } label: {
            HStack(spacing: 12) {
                RoundedRectangle(cornerRadius: 5)
                    .fill(configuration.isOn ? Theme.text : .clear)
                    .overlay(RoundedRectangle(cornerRadius: 5)
                        .strokeBorder(configuration.isOn ? Theme.text : Color(hex: 0x4A4A52), lineWidth: 1.5))
                    .overlay {
                        if configuration.isOn {
                            Path { $0.addLines([CGPoint(x: 4, y: 9.5), CGPoint(x: 7.5, y: 13), CGPoint(x: 14, y: 5.5)]) }
                                .stroke(Theme.ground, style: StrokeStyle(lineWidth: 2.2, lineCap: .round, lineJoin: .round))
                        }
                    }
                    .frame(width: 18, height: 18)
                configuration.label
                Spacer(minLength: 0)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityRepresentation { Toggle(isOn: configuration.$isOn) { configuration.label } }
    }
}
