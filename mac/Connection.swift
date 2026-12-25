import AppKit
import SwiftUI

// MARK: - Script data (card-import.py, see "Connection" in docs/design.md)

struct Connection: Codable, Equatable { var host = "", login = "", address = "", root = "", share = "", user = "" }

/// --connection
struct Stranger: Decodable { let id, message: String }

struct ConnectionState: Decodable {
    let configured, locked: Bool
    let problem: String?
    let host, login, address, root, share, user: String
    var stranger: Stranger? = nil  // the storage computer now holds a library this Mac does not know
    var fields: Connection { Connection(host: host, login: login, address: address, root: root, share: share, user: user) }
}

/// One line of --test-connection.
struct TestLine: Decodable {
    let step: String
    let ok: Bool
    let message, command: String?
}

/// --folders
struct Folders: Decodable {
    struct Folder: Decodable {
        let path: String
        let videos: Int
        var loose: Int? = nil  // videos directly inside, which only a whole-folder project can hold
        var deep: Bool? = nil  // its folders have folders of their own
        var children: [Folder]? = nil
    }
    let folders: [Folder]
    var ready: Bool? = nil  // false until the storage computer has sent its first file list
}

// MARK: - Connection page

/// Unlike the other pages this one saves only when asked.
@MainActor final class ConnectionModel: ObservableObject {
    enum Mark: String { case waiting = "Waiting", running = "Running", ok = "OK", failed = "Failed" }
    struct Step: Identifiable {
        let id, title: String
        var mark = Mark.waiting
        var message = ""
        var command: String?
    }
    private static let titles = [("reach", "Reach"), ("login", "Log in"), ("tools", "Tools"),
                                 ("folder", "Media folder"), ("share", "Shared folder"), ("proxies", "Proxy maker")]

    @Published var draft = Connection() {
        didSet { if draft != oldValue { stopTest(); steps = []; error = nil } }  // old results say nothing now
    }
    @Published private(set) var stored = Connection()
    @Published private(set) var state: ConnectionState?
    @Published private(set) var loadError: String?
    @Published private(set) var steps: [Step] = []
    @Published private(set) var testing = false
    @Published private(set) var saving = false
    @Published private(set) var error: String?
    @Published var waiting = false  // for the first file list
    var onState: (ConnectionState) -> Void = { _ in }
    var onSaved: () -> Void = {}
    private var process: Process?
    private var attempt = 0

    var changed: Bool { draft != stored }
    var complete: Bool { ![draft.host, draft.address, draft.root, draft.share, draft.user].contains("") }

    func load() {
        loadError = nil
        Script.connection { state, error in
            if let state { self.apply(state) } else { self.loadError = error ?? "The connection could not be read." }
        }
    }

    func apply(_ state: ConnectionState) {
        let typed = changed  // typed since the last save: keep it
        self.state = state
        stored = state.fields
        if !typed { draft = stored }
        onState(state)
    }

    func discard() { draft = stored }

    /// Cancel is the default, so Return never accepts.
    static func useLibrary(_ stranger: Stranger, _ done: @escaping @MainActor (String?) -> Void) {
        let alert = NSAlert()
        alert.messageText = "Use this library?"
        alert.informativeText = "This Mac will follow the new library. Files that are only in the old one are no longer updated."
        alert.addButton(withTitle: "Cancel")
        alert.addButton(withTitle: "Use this library").keyEquivalent = ""
        NSApp.activate()
        guard alert.runModal() == .alertSecondButtonReturn else { return }
        Script.run(Script.card, ["--accept-library"],
                   input: try? JSONSerialization.data(withJSONObject: ["library": stranger.id])) { done($0.error) }
    }

    func useLibrary(_ stranger: Stranger) {
        Self.useLibrary(stranger) { error in
            if let error { self.error = error } else { self.load() }
        }
    }

    private var input: Data? { try? JSONEncoder().encode(draft) }

    func test() {
        stopTest()
        error = nil
        steps = Self.titles.map { Step(id: $0.0, title: $0.1) }
        steps[0].mark = .running
        testing = true
        let this = attempt
        process = Script.run(Script.card, ["--test-connection"], input: input, line: { data in
            guard this == self.attempt, let line = try? JSONDecoder().decode(TestLine.self, from: data),
                  let index = self.steps.firstIndex(where: { $0.id == line.step }) else { return }
            self.steps[index].mark = line.ok ? .ok : .failed
            self.steps[index].message = line.message ?? ""
            self.steps[index].command = line.command
            for i in self.steps.indices where self.steps[i].mark == .running { self.steps[i].mark = .waiting }
            if let next = self.steps.indices.first(where: { $0 > index && self.steps[$0].mark == .waiting }) {
                self.steps[next].mark = .running
            }
        }) { result in
            guard this == self.attempt else { return }
            self.testing = false
            self.process = nil
            for i in self.steps.indices where self.steps[i].mark == .running { self.steps[i].mark = .waiting }
            // With a failed step the rest is explained; without one, every step must have answered.
            if !self.steps.contains(where: { $0.mark == .failed }),
               result.error != nil || self.steps.contains(where: { $0.mark == .waiting }) {
                self.error = result.error ?? "The test did not finish. Try again."
            }
        }
    }

    /// Cancel, an edit, or the window closing.
    func stopTest() {
        attempt += 1
        if process?.isRunning == true { process?.terminate() }
        process = nil
        if testing { testing = false; steps = [] }
    }

    func save(_ done: @escaping @MainActor (Bool) -> Void = { _ in }) {
        guard !saving else { return }
        stopTest()
        error = nil
        saving = true
        let sending = draft
        SettingsModel.pending += 1  // quitting waits
        Script.run(Script.card, ["--connect"], input: input) { result in
            self.saving = false
            SettingsModel.pending -= 1
            if let error = result.error {
                self.error = error
                return done(false)
            }
            self.stored = sending
            self.onSaved()
            self.load()
            done(true)
        }
    }

    static let sampleStranger = Stranger(id: "sample",
                                         message: "The storage computer now holds a different library than the one this Mac follows.")

    var shareURL: URL? {
        var url = URLComponents()
        url.scheme = "smb"
        url.user = draft.user
        url.host = draft.address
        url.path = "/" + draft.share
        return url.url
    }

    /// Made-up data for pictures: "saved", "testing", "failed" or "stranger". Runs no script.
    static func sample(_ kind: String = "saved") -> ConnectionModel {
        let model = ConnectionModel()
        model.apply(ConnectionState(configured: true, locked: false, problem: nil, host: "studio-pc", login: "",
                                    address: "studio-pc.local", root: "D:/Media", share: "Media", user: "editor",
                                    stranger: kind == "stranger" ? sampleStranger : nil))
        guard kind == "testing" || kind == "failed" else { return model }
        model.steps = titles.map { Step(id: $0.0, title: $0.1) }
        for i in 0..<(kind == "testing" ? 2 : 6) { model.steps[i].mark = .ok }
        if kind == "testing" {
            model.steps[2].mark = .running
            model.testing = true
        } else {
            model.steps[4].mark = .failed
            model.steps[4].message = "This Mac cannot open the shared folder “Media” yet."
            model.steps[4].command = "ssh studio-pc \"powershell New-SmbShare -Name Media -Path D:\\Media\""
        }
        return model
    }
}

struct ConnectionView: View {
    @ObservedObject var model: ConnectionModel

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let state = model.state {
                ScrollViewReader { scroll in
                    ScrollView {
                        page(state).padding(.horizontal, 24).padding(.top, 14).padding(.bottom, 12)
                    }
                    .onChange(of: model.steps.map(\.mark), initial: true) { _, marks in
                        if !marks.isEmpty { scroll.scrollTo("results", anchor: .bottom) }
                    }
                }
                Theme.raised.frame(height: 1)
                bar
            } else {
                VStack(spacing: 12) {
                    if let error = model.loadError {
                        Text("multflow could not read the connection.").fontWeight(.semibold)
                        ScrollView {
                            Text(error).foregroundStyle(Theme.quiet).textSelection(.enabled)
                                .frame(maxWidth: .infinity)
                        }
                        .frame(maxHeight: 160)
                        Button("Try again") { model.load() }.buttonStyle(FlowButton())
                    } else {
                        ProgressView().controlSize(.small)
                        Text("Loading…").foregroundStyle(Theme.quiet)
                    }
                }
                .padding(32)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
    }

    private func page(_ state: ConnectionState) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("Connection").font(.system(size: 18, weight: .semibold)).accessibilityAddTraits(.isHeader)
            Text("The computer that keeps your media. It can be a Windows PC or a Mac.")
                .foregroundStyle(Theme.quiet).padding(.top, 4)
            if let stranger = state.stranger {
                VStack(alignment: .leading, spacing: 10) {
                    HStack(alignment: .top, spacing: 10) {
                        Icon(.warn, size: 16)
                        Text(stranger.message).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                    }
                    .foregroundStyle(Theme.danger)
                    Button("Use this library") { model.useLibrary(stranger) }.buttonStyle(FlowButton())
                }
                .padding(12).frame(maxWidth: .infinity, alignment: .leading)
                .background(Theme.dangerFill, in: RoundedRectangle(cornerRadius: 12))
                .padding(.top, 12)
            }
            if let problem = state.problem {
                Text(problem).foregroundStyle(Theme.danger).textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true).padding(.top, 10)
            }
            if state.locked {
                Text("This Mac already holds projects from that computer, so its name, shared folder and media folder can’t change.")
                    .font(.system(size: 12)).foregroundStyle(Theme.quiet)
                    .fixedSize(horizontal: false, vertical: true).padding(.top, 8)
            }
            Grid(alignment: .topLeading, horizontalSpacing: 16, verticalSpacing: 10) {
                GridRow {
                    field("Storage computer", \.host, "studio-pc", "Its name, IP address or SSH name", locked: state.locked)
                    field("Address", \.address, "studio-pc.local", "Where the shared folder is reached")
                }
                GridRow {
                    field("Login name", \.login, "Optional", "For SSH, if your SSH setup has none")
                    field("Share user", \.user, "editor", "The account for the shared folder")
                }
                GridRow {
                    field("Shared folder", \.share, "Media", "The share’s name on that computer", locked: state.locked)
                    field("Media folder on that computer", \.root, "D:/Media or /Users/you/Media",
                          "Where your projects are kept", locked: state.locked)
                }
            }
            .padding(.top, 14)
            .disabled(model.saving)
            Text("Any address this Mac can reach works: home network, Ethernet or a VPN such as Tailscale. macOS asks for the share’s password and keeps it in the Keychain.")
                .font(.system(size: 12)).foregroundStyle(Theme.quiet)
                .fixedSize(horizontal: false, vertical: true).padding(.top, 12)
            if !model.steps.isEmpty { results.padding(.top, 14).id("results") }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func field(_ title: String, _ key: WritableKeyPath<Connection, String>, _ example: String, _ help: String,
                       locked: Bool = false) -> some View {
        let text = model.draft[keyPath: key]
        return VStack(alignment: .leading, spacing: 4) {
            Text(title).fontWeight(.medium).accessibilityHidden(true)
            // Drawn by hand: a plain field's own placeholder ignores the quiet colour.
            ZStack(alignment: .leading) {
                if text.isEmpty {
                    Text(example).lineLimit(1).foregroundStyle(Theme.quiet.opacity(0.6)).accessibilityHidden(true)
                }
                TextField("", text: Binding(get: { model.draft[keyPath: key] }, set: { model.draft[keyPath: key] = $0 }))
                    .textFieldStyle(.plain).foregroundStyle(locked ? Theme.quiet : Theme.text).disabled(locked)
                    .accessibilityLabel(title).accessibilityHint(help)
            }
            .padding(.horizontal, 10).frame(height: 30)
            .background(locked ? Theme.surface : Theme.raised, in: RoundedRectangle(cornerRadius: 8))
            Text(help).font(.system(size: 12)).foregroundStyle(Theme.quiet).accessibilityHidden(true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var results: some View {
        VStack(alignment: .leading, spacing: 10) {
            Grid(alignment: .leading, horizontalSpacing: 16, verticalSpacing: 8) {
                ForEach([0, 2, 4], id: \.self) { first in
                    GridRow {
                        ForEach(model.steps[first..<first + 2]) { step($0) }
                    }
                }
            }
            ForEach(model.steps.filter { $0.mark == .failed }) { failure($0) }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .surface()
    }

    private func step(_ step: ConnectionModel.Step) -> some View {
        HStack(spacing: 8) {
            Group {
                switch step.mark {
                case .waiting: Circle().strokeBorder(Theme.line, lineWidth: 1.5).frame(width: 12, height: 12)
                case .running: ProgressView().controlSize(.mini)
                case .ok: Icon(.check, size: 16)
                case .failed: Icon(.warn, size: 16).foregroundStyle(Theme.danger)
                }
            }
            .frame(width: 16, height: 16)
            Text(step.title)
                .foregroundStyle(step.mark == .failed ? Theme.danger : step.mark == .waiting ? Theme.quiet : Theme.text)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(step.title).accessibilityValue(step.mark.rawValue)
    }

    private func failure(_ step: ConnectionModel.Step) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(step.message.isEmpty ? "\(step.title) failed." : step.message)
                .textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
            if let command = step.command {
                HStack(alignment: .top, spacing: 8) {
                    Text(command).font(.system(size: 12, design: .monospaced)).textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 8)
                    Button("Copy") {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(command, forType: .string)
                    }
                    .buttonStyle(FlowButton()).accessibilityLabel("Copy the command")
                }
                .padding(.leading, 10)
                .background(Theme.ground, in: RoundedRectangle(cornerRadius: 8))
            }
            if step.id == "share", let url = model.shareURL {
                Button("Open in Finder") { NSWorkspace.shared.open(url) }.buttonStyle(FlowButton())
            }
        }
    }

    private var bar: some View {
        HStack(spacing: 8) {
            if let error = model.error {
                ScrollView {
                    Text(error).foregroundStyle(Theme.danger).textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .frame(height: 48)
            } else {
                if model.saving { Text("Saving…").foregroundStyle(Theme.quiet) }
                if model.waiting {
                    ProgressView().controlSize(.small)
                    Text("Waiting for the list of your folders…").font(.system(size: 12)).foregroundStyle(Theme.quiet)
                }
                Spacer()
            }
            if model.testing {
                Button("Cancel test") { model.stopTest() }.buttonStyle(FlowButton())
            } else {
                Button("Test connection") { model.test() }.buttonStyle(FlowButton())
                    .disabled(!model.complete || model.saving)
            }
            Button("Save") { model.save() }.buttonStyle(FlowButton(kind: .primary))
                .disabled(!model.changed || model.saving)
        }
        .padding(.horizontal, 24).padding(.vertical, 10)
    }
}

// MARK: - Which folders are projects

@MainActor final class FolderCheck: ObservableObject {
    let folders: [Folders.Folder]
    @Published var split: Set<String>  // folders whose folders are each a project
    @Published private(set) var saving = false
    @Published private(set) var error: String?
    var later: () -> Void = {}
    var confirmed: () -> Void = {}

    init(_ folders: [Folders.Folder]) {
        self.folders = folders
        split = Set(folders.filter { ($0.loose ?? 0) == 0 }.map(\.path))
    }

    private func projects(_ folder: Folders.Folder) -> [String] {
        split.contains(folder.path) ? (folder.children ?? []).flatMap(projects) : [folder.path]
    }

    var request: [String: [String]] {
        ["projects": folders.flatMap(projects), "confirmed": folders.map(\.path)]
    }

    func confirm() {
        guard !saving else { return }
        saving = true
        error = nil
        Script.run(Script.card, ["--mark-projects"], input: try? JSONSerialization.data(withJSONObject: request)) { result in
            self.saving = false
            if let error = result.error { self.error = error } else { self.confirmed() }
        }
    }

    static func sample() -> FolderCheck {
        typealias Folder = Folders.Folder
        let check = FolderCheck([
            Folder(path: "projects/video/2026", videos: 123, children: [
                Folder(path: "projects/video/2026/Coast drive", videos: 78),
                Folder(path: "projects/video/2026/Cars", videos: 45, deep: true, children: [
                    Folder(path: "projects/video/2026/Cars/Blue coupe", videos: 30),
                    Folder(path: "projects/video/2026/Cars/Red wagon", videos: 15)])]),
            Folder(path: "projects/video/Harbor detail", videos: 103, loose: 4, children: [
                Folder(path: "projects/video/Harbor detail/broll", videos: 99)]),
        ])
        check.split.insert("projects/video/2026/Cars")
        return check
    }
}

struct FolderCheckView: View {
    @ObservedObject var model: FolderCheck

    private func videos(_ count: Int) -> String { "\(count) video\(count == 1 ? "" : "s")" }
    private func name(_ path: String) -> String { path.split(separator: "/").dropFirst(2).joined(separator: " / ") }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("Which of these are projects?").font(.system(size: 18, weight: .semibold))
                .accessibilityAddTraits(.isHeader)
            Text("These folders keep videos in folders of their own.")
                .foregroundStyle(Theme.quiet).padding(.top, 4)
            Capped(height: 380) {
                ScrollView {
                    VStack(spacing: 8) {
                        ForEach(model.folders, id: \.path) { group($0) }
                    }
                }
            }
            .padding(.top, 14)
            .disabled(model.saving)
            if let error = model.error {
                ScrollView {
                    Text(error).foregroundStyle(Theme.danger).textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .frame(height: 72).padding(.top, 10)
            }
            HStack(spacing: 8) {
                Spacer()
                Button("Later") { model.later() }.buttonStyle(FlowButton()).keyboardShortcut(.cancelAction)
                Button("Confirm") { model.confirm() }.buttonStyle(FlowButton(kind: .primary))
                    .keyboardShortcut(.defaultAction)
            }
            .disabled(model.saving)
            .padding(.top, 16)
        }
        .padding(20)
        .frame(width: 460)
        .fixedSize(horizontal: false, vertical: true)
        .themed()
    }

    private func group(_ folder: Folders.Folder) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            title(folder).fontWeight(.semibold)
            choices(folder, "This whole folder is one project", "Each folder inside is a project")
        }
        .padding(12)
        .surface()
    }

    private func title(_ folder: Folders.Folder, short: Bool = false) -> some View {
        HStack {
            Text(short ? (folder.path as NSString).lastPathComponent : name(folder.path))
                .lineLimit(1).truncationMode(.middle).help(folder.path)
            Spacer()
            Text(videos(folder.videos)).font(.system(size: 12)).fontWeight(.regular).foregroundStyle(Theme.quiet)
        }
    }

    /// Whole or split, and when split the folders inside, which may offer the same again.
    private func choices(_ folder: Folders.Folder, _ whole: String, _ each: String) -> AnyView {
        let split = model.split.contains(folder.path), loose = (folder.loose ?? 0) > 0
        return AnyView(VStack(alignment: .leading, spacing: 8) {
            choice(whole, !split) { model.split.remove(folder.path) }
            choice(each, split) { model.split.insert(folder.path) }.disabled(loose).opacity(loose ? 0.4 : 1)
            if loose {
                Text("Some videos are directly in this folder.")
                    .font(.system(size: 12)).foregroundStyle(Theme.quiet).padding(.leading, 24)
            }
            if split {
                ForEach(folder.children ?? [], id: \.path) { child in
                    VStack(alignment: .leading, spacing: 8) {
                        title(child, short: true)
                        if child.deep == true { choices(child, "One project", "Each folder inside it is a project") }
                    }
                    .padding(.leading, 24)
                }
            }
        })
    }

    private func choice(_ title: String, _ selected: Bool, _ pick: @escaping () -> Void) -> some View {
        Button(action: pick) {
            HStack(spacing: 8) {
                Circle().strokeBorder(selected ? Theme.text : Color(hex: 0x4A4A52), lineWidth: selected ? 5 : 1.5)
                    .frame(width: 16, height: 16)
                Text(title)
                Spacer(minLength: 0)
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? .isSelected : [])
    }
}
