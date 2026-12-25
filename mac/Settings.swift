import AppKit
import SwiftUI

// MARK: - Settings window

/// Every change saves by itself. `stored` is what config.json holds, `draft` is what the window shows,
/// both keyed like `card-import.py --settings`, and only keys that differ are sent.
@MainActor final class SettingsModel: ObservableObject {
    struct Edit { let id: String; var text: String; let commit: (String) -> Void }

    @Published var others: [OtherVolume]
    @Published var pane: String { didSet { commit(); adding = nil } }
    @Published private(set) var stored: [String: NSObject] = [:]
    @Published private(set) var draft: [String: NSObject] = [:]
    @Published private(set) var loadError: String?
    @Published private(set) var error: String?
    @Published var editing: Edit?  // half-typed text stays here, so it is never saved early
    @Published var adding: String?  // the "add" field that is open
    var close: () -> Void = {}
    var saved: () -> Void = {}
    let connection: ConnectionModel
    @Published var configured: Bool?  // nil until --connection answers
    var connected: () -> Void = {}  // the connection was saved
    var strangerChanged: (Stranger?) -> Void = { _ in }
    var closed = false  // nobody sees `error` any more
    static var pending = 0  // saves running, so quitting can wait for them
    private var live = true, saving = false, revision = 0

    init(others: [OtherVolume], select: String? = nil) {
        self.others = others
        pane = select ?? "general"
        connection = ConnectionModel()
        link()
        load()
        connection.load()
    }

    private init(select: String, connection: ConnectionModel) {
        others = [OtherVolume(path: "/Volumes/Field recorder", name: "Field recorder", id: "sample:recorder", icon: nil)]
        pane = select
        live = false
        self.connection = connection
        configured = true
    }

    private func link() {
        connection.onState = { [weak self] state in
            self?.configured = state.configured
            self?.strangerChanged(state.stranger)
        }
        connection.onSaved = { [weak self] in
            guard let self else { return }
            configured = true
            load()
            connected()
        }
    }

    /// Made-up data for pictures. Runs no script.
    static func sample(select: String, _ connection: ConnectionModel? = nil) -> SettingsModel {
        let model = SettingsModel(select: select, connection: connection ?? .sample())
        model.apply(Setup(
            folders: ["music", "final"], keep_local: ["audio"],
            devices: ["sample:1": Device(name: "a6400", folder: "a6400footage", icon: "mirrorless"),
                      "sample:2": Device(name: "Osmo Action 5", folder: "osmoaction5footage", icon: "action")],
            settings: Preferences(card_action: "import")))
        return model
    }

    var loaded: Bool { !stored.isEmpty }

    func load() {
        loadError = nil
        Script.setup { setup, error in
            if let setup { self.apply(setup) } else { self.loadError = error ?? "The settings could not be read." }
        }
    }

    /// An import may have remembered a camera since: read again when the window comes back, if nothing is pending.
    func refresh() {
        guard live, loaded, !saving, editing == nil, draft == stored else { return }
        let before = revision
        Script.setup { setup, _ in
            if let setup, before == self.revision, !self.saving { self.apply(setup) }
        }
    }

    private func apply(_ setup: Setup) {
        var values = (try? JSONSerialization.jsonObject(with: JSONEncoder().encode(setup.settings)))
            as? [String: NSObject] ?? [:]
        values["project_folders"] = setup.folders as NSArray
        values["keep_local"] = setup.keep_local as NSArray
        values["devices"] = plain(setup.devices) as NSDictionary
        (stored, draft) = (values, values)
    }

    var devices: [String: [String: String]] { draft["devices"] as? [String: [String: String]] ?? [:] }
    func list(_ key: String) -> [String] { draft[key] as? [String] ?? [] }
    func text(_ key: String) -> String { draft[key] as? String ?? "" }
    func flag(_ key: String) -> Bool { draft[key] as? Bool ?? false }
    func number(_ key: String) -> Int { draft[key] as? Int ?? 0 }

    func change(_ key: String, _ value: Any) {
        guard loaded else { return }
        revision += 1
        error = nil
        draft[key] = (value as AnyObject) as? NSObject
        pump()
    }

    /// One save at a time.
    private func pump() {
        guard !saving, let key = draft.keys.sorted().first(where: { draft[$0] != stored[$0] }),
              let value = draft[key] else { return }
        guard live else { stored[key] = value; return }
        saving = true
        Self.pending += 1
        // Holds self, so a save queued as the window closes still happens.
        Script.save([key: value]) { error in
            self.saving = false
            if let error {
                self.error = error
                // A newer pick made while this one was saving still gets its turn.
                if self.draft[key] == value { self.draft[key] = self.stored[key] }
            } else {
                self.stored[key] = value
                self.saved()
            }
            self.pump()
            if let error, self.closed {
                let alert = NSAlert()
                alert.messageText = "A setting was not saved"
                alert.informativeText = error
                NSApp.activate()
                alert.runModal()
            }
            Self.pending -= 1
        }
    }

    func type(_ id: String, _ text: String, over current: String, _ commit: @escaping (String) -> Void) {
        if editing?.id != id {
            guard text != current else { return }
            self.commit()
        }
        editing = Edit(id: id, text: text, commit: commit)
    }

    func commit() {
        guard let edit = editing else { return }
        editing = nil
        edit.commit(edit.text.trimmingCharacters(in: .whitespaces))
    }

    private func refuse(_ message: String) { error = message }

    private func taken(_ name: String, in names: [String]) -> Bool {
        names.contains { $0.lowercased() == name.lowercased() }
    }

    /// Camera folders and the other folders sit side by side in every project, so no name may repeat.
    private func taken(_ name: String, device: String? = nil, folder: String? = nil) -> Bool {
        let names = devices.filter { $0.key != device }.compactMap { $0.value["folder"] }
            + list("project_folders").filter { $0 != folder }
        return names.contains { $0.lowercased() == name.lowercased() }
    }

    func addCategory(_ name: String) {
        guard !name.isEmpty else { return }
        guard !taken(name) else { return refuse("There is already a folder named \(name).") }
        change("project_folders", list("project_folders") + [name])
    }

    func renameCategory(_ old: String, _ name: String) {
        guard !name.isEmpty else { return refuse("A category needs a name.") }
        guard !taken(name, folder: old) else { return refuse("There is already a folder named \(name).") }
        change("project_folders", list("project_folders").map { $0 == old ? name : $0 })
    }

    func add(_ name: String, to key: String) {
        guard !name.isEmpty else { return }
        guard !list(key).contains(where: { $0.lowercased() == name.lowercased() }) else {
            return refuse("\(name) is already in the list.")
        }
        change(key, list(key) + [name])
    }

    func setDevice(_ id: String, _ key: String, _ value: String) {
        guard !value.isEmpty else { return refuse("A camera needs a \(key).") }
        if key == "folder", taken(value, device: id) { return refuse("There is already a folder named \(value).") }
        var all = devices
        all[id]?[key] = value
        change("devices", all)
    }

    func removeDevice(_ id: String) {
        var all = devices
        all[id] = nil
        change("devices", all)
    }

    func alwaysDetect(_ volume: OtherVolume) {
        // A name Windows can store, and the folder card-import.py would suggest.
        let name = volume.name.components(separatedBy: CharacterSet(charactersIn: "<>:\"/|?*\\")).joined(separator: " ")
            .trimmingCharacters(in: CharacterSet(charactersIn: ". "))
        let slug = volume.name.lowercased().filter { $0.isASCII && ($0.isLetter || $0.isNumber) }
        var all = devices
        var folder = slug + "footage", number = 1
        while taken(folder, device: volume.id) { number += 1; folder = slug + "footage \(number)" }
        all[volume.id] = ["name": name.isEmpty ? "Drive" : name, "folder": folder, "icon": volume.icon ?? "drive"]
        change("devices", all)
    }

    /// Stable order, so a row does not jump while it is renamed.
    var cameras: [String] { devices.keys.sorted() }

    /// The icon of a device saved before devices had one.
    func icon(_ id: String) -> String {
        if let icon = devices[id]?["icon"] { return icon }
        if id.hasPrefix("sony:ILME") { return "cinema" }
        if id.hasPrefix("sony:") { return "mirrorless" }
        return id.hasPrefix("dji:") ? "action" : "card"
    }
}

struct SettingsView: View {
    @ObservedObject var model: SettingsModel

    private static let panes: [(id: String, title: String, glyph: Glyph)] = [
        ("connection", "Connection", .link), ("general", "General", .gear), ("organization", "Organization", .folder),
        ("cameras", "Cameras", .mirrorless), ("storage", "Storage", .drive),
    ]

    var body: some View {
        HStack(spacing: 0) {
            VStack(spacing: 2) {
                ForEach(Self.panes, id: \.id) { pane in
                    let selected = model.pane == pane.id
                    Button { model.pane = pane.id } label: {
                        HStack(spacing: 9) {
                            Icon(pane.glyph, size: 17)
                            Text(pane.title).fontWeight(selected ? .medium : .regular)
                            Spacer(minLength: 0)
                        }
                        .foregroundStyle(selected ? Theme.text : Theme.quiet)
                        .padding(.horizontal, 10).frame(height: 32)
                        .background(selected ? Theme.raised : .clear, in: RoundedRectangle(cornerRadius: 8))
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityAddTraits(selected ? .isSelected : [])
                }
                Spacer()
            }
            .padding(.horizontal, 10).padding(.top, 13)
            .frame(width: 172)
            Theme.raised.frame(width: 1)
            VStack(alignment: .leading, spacing: 0) {
                if model.pane == "connection" {
                    ConnectionView(model: model.connection)
                } else if model.configured == false {
                    VStack(spacing: 12) {
                        Text("Connect your storage computer first.").foregroundStyle(Theme.quiet)
                        Button("Open Connection") { model.pane = "connection" }.buttonStyle(FlowButton())
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else if model.loaded {
                    ScrollView {
                        content.padding(.horizontal, 24).padding(.top, 14).padding(.bottom, 20)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    if let error = model.error {
                        Text(error).foregroundStyle(Theme.danger).lineLimit(3).textSelection(.enabled)
                            .help(error).padding(.horizontal, 24).padding(.vertical, 10)
                    }
                } else {
                    waiting
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        }
        .frame(width: 760, height: 468)
        .themed()
        .background(WindowWatch(model: model))
        .onExitCommand { model.commit(); model.close() }
    }

    private var waiting: some View {
        VStack(spacing: 12) {
            if let error = model.loadError {
                Text("multflow could not open your settings.").fontWeight(.semibold)
                Text(error).foregroundStyle(Theme.quiet).multilineTextAlignment(.center)
                    .lineLimit(6).textSelection(.enabled)
                Button("Try again") { model.load() }.buttonStyle(FlowButton())
            } else {
                ProgressView().controlSize(.small)
                Text("Loading settings…").foregroundStyle(Theme.quiet)
            }
        }
        .padding(32)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    @ViewBuilder private var content: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(Self.panes.first { $0.id == model.pane }?.title ?? "")
                .font(.system(size: 18, weight: .semibold)).accessibilityAddTraits(.isHeader)
            switch model.pane {
            case "organization": organization
            case "cameras": cameras
            case "storage": storage
            default: general
            }
        }
    }

    // MARK: General and Storage

    private var general: some View {
        VStack(spacing: 0) {
            row("Menu bar icon", "When needed shows it only while a card or upload is active") {
                menu("menu_icon", "Menu bar icon", [("always", "Always"), ("needed", "When needed")])
            }
            row("When a card connects") {
                menu("card_action", "When a card connects",
                     [("import", "Open Import"), ("notify", "Notify me"), ("none", "Do nothing")])
            }
            row("Notify when clips are ready") { toggle("notify_ready", "Notify when clips are ready") }
            row("Start a new shoot after a pause of", "Groups the clips on a card by when you filmed them", last: true) {
                numbers("shoot_gap_hours", "Pause before a new shoot", [1, 2, 3, 4, 6, 8, 12, 24]) {
                    "\($0) hour\($0 == 1 ? "" : "s")"
                }
            }
        }
        .padding(.top, 12)
    }

    private var storage: some View {
        VStack(spacing: 0) {
            row("Keep full-size files of new projects", "Off: only proxies download, until you import a card or choose Cache") {
                toggle("cache_new", "Keep full-size files of new projects")
            }
            row("Always leave free", "Full-size downloads stop before this") {
                numbers("reserve_gb", "Always leave free", [10, 20, 30, 50, 100, 200, 500], width: 110) { "\($0) GB" }
            }
            row("Go slower while Resolve is open", "Leaves the network to your edit") {
                toggle("slow_with_resolve", "Go slower while Resolve is open")
            }
            row("Folders always kept on this Mac", last: true) {
                chips("keep_local", "Folder kept on this Mac").frame(maxWidth: 250, alignment: .trailing)
            }
        }
        .padding(.top, 12)
    }

    private func row(_ title: String, _ note: String? = nil, last: Bool = false,
                     @ViewBuilder control: () -> some View) -> some View {
        VStack(spacing: 0) {
            HStack(spacing: 16) {
                VStack(alignment: .leading, spacing: 1) {
                    Text(title).fontWeight(.medium)
                    if let note { Text(note).font(.system(size: 12)).foregroundStyle(Theme.quiet) }
                }
                .accessibilityElement(children: .combine)
                Spacer(minLength: 0)
                control()
            }
            .padding(.vertical, 13)
            if !last { Theme.raised.frame(height: 1) }
        }
    }

    private func toggle(_ key: String, _ label: String) -> some View {
        Toggle(isOn: Binding(get: { model.flag(key) }, set: { model.change(key, $0) })) {
            Text(label).lineLimit(1).frame(width: 0).hidden()
        }
        .toggleStyle(FlowToggle()).fixedSize()
        .accessibilityLabel(label)
    }

    private func dropdown(_ label: String, _ current: String, width: CGFloat = 150, @ViewBuilder items: () -> some View) -> some View {
        Menu { items() } label: {
            HStack {
                Text(current)
                Spacer()
                Icon(.down, size: 14).foregroundStyle(Theme.quiet)
            }
            .padding(.horizontal, 10).frame(width: width, height: 32)
            .background(Theme.raised, in: RoundedRectangle(cornerRadius: 8))
            .contentShape(Rectangle())
        }
        .darkMenu()
        .accessibilityLabel(label).accessibilityValue(current)
    }

    private func menu(_ key: String, _ label: String, _ choices: [(String, String)]) -> some View {
        dropdown(label, choices.first { $0.0 == model.text(key) }?.1 ?? model.text(key)) {
            ForEach(choices, id: \.0) { value, title in Button(title) { model.change(key, value) } }
        }
    }

    private func numbers(_ key: String, _ label: String, _ presets: [Int], width: CGFloat = 150, title: @escaping (Int) -> String) -> some View {
        dropdown(label, title(model.number(key)), width: width) {
            ForEach(Set(presets + [model.number(key)]).sorted(), id: \.self) { value in
                Button(title(value)) { model.change(key, value) }
            }
        }
    }

    // MARK: Organization

    private var organization: some View {
        VStack(alignment: .leading, spacing: 0) {
            subtitle("The folders inside every project")
            HStack(alignment: .top, spacing: 24) {
                VStack(alignment: .leading, spacing: 6) {
                    heading("Categories").padding(.bottom, 2)
                    ForEach(model.cameras, id: \.self) { cameraCategory($0) }
                    ForEach(model.list("project_folders"), id: \.self) { category($0) }
                    adder("category", "Add category", "Category name") { model.addCategory($0) }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                VStack(alignment: .leading, spacing: 10) {
                    tree
                    Text("You choose where each project goes when you import. A camera’s folder is added when you import from it.")
                        .font(.system(size: 12)).foregroundStyle(Theme.quiet).fixedSize(horizontal: false, vertical: true)
                }
                .frame(width: 224)
            }
            .padding(.top, 16)
        }
    }

    private func cameraCategory(_ id: String) -> some View {
        let name = model.devices[id]?["name"] ?? ""
        return HStack(spacing: 8) {
            Icon(.device(model.icon(id)), size: 17).frame(width: 22)
            EditField(model: model, id: "org/camera/" + id, label: "Footage folder for \(name)",
                      value: model.devices[id]?["folder"] ?? "") { model.setDevice(id, "folder", $0) }
                .font(.system(size: 12, design: .monospaced))
                .field()
            Text(name).font(.system(size: 12)).foregroundStyle(Theme.quiet).lineLimit(1)
                .frame(width: 96, alignment: .leading).help(name).accessibilityHidden(true)
        }
    }

    private func category(_ name: String) -> some View {
        HStack(spacing: 8) {
            Icon(.folder, size: 17).foregroundStyle(Theme.quiet).frame(width: 22)
            EditField(model: model, id: "org/folder/" + name, label: "Category \(name)", value: name) {
                model.renameCategory(name, $0)
            }
            .font(.system(size: 12, design: .monospaced))
            .field()
            // As wide as a camera's caption, so the fields line up.
            remove("Remove category \(name)") {
                model.change("project_folders", model.list("project_folders").filter { $0 != name })
            }
            .frame(width: 96, alignment: .leading)
        }
    }

    private var tree: some View {
        var seen = Set<String>()
        let cameras = model.cameras.compactMap { model.devices[$0]?["folder"] }.filter { seen.insert($0.lowercased()).inserted }
        let others = model.list("project_folders").filter { seen.insert($0.lowercased()).inserted }
        return VStack(alignment: .leading, spacing: 0) {
            Text("What you’ll get").font(.system(size: 12)).foregroundStyle(Theme.quiet).padding(.bottom, 8)
            branch("Your project", 0, Theme.text)
            ForEach(cameras, id: \.self) { branch($0, 1, Theme.text, icon: Theme.accent) }
            ForEach(others, id: \.self) { branch($0, 1, Theme.quiet) }
        }
        .padding(.horizontal, 14).padding(.vertical, 14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .surface()
        .accessibilityElement(children: .combine)
    }

    private func branch(_ name: String, _ depth: Int, _ color: Color, icon: Color? = nil) -> some View {
        HStack(spacing: 8) {
            Icon(.folder, size: 15).foregroundStyle(icon ?? color)
            Text(name).font(.system(size: 12, design: .monospaced)).foregroundStyle(color)
                .lineLimit(1).truncationMode(.middle)
        }
        .padding(.leading, CGFloat(depth) * 17)
        .frame(height: 24)
    }

    // MARK: Cameras

    private var cameras: some View {
        let others = model.others.filter { model.devices[$0.id] == nil }
        return VStack(alignment: .leading, spacing: 0) {
            subtitle("Click an icon to change it. Clips go into the folder on the right.")
            VStack(spacing: 0) {
                ForEach(model.cameras, id: \.self) { camera($0) }
                if model.cameras.isEmpty {
                    Text("No cameras saved yet. They appear here after their first import.")
                        .foregroundStyle(Theme.quiet).padding(.vertical, 8)
                }
            }
            .padding(.top, 8)
            if others.isEmpty {
                Text("Recognized cameras work by themselves; other connected drives will show here.")
                    .foregroundStyle(Theme.quiet).padding(.top, 20)
            } else {
                heading("Connected, not a camera").padding(.top, 20).padding(.bottom, 10)
                ForEach(others, id: \.id) { volume in
                    HStack(spacing: 12) {
                        DeviceTile(glyph: .device(volume.icon ?? "drive"), color: Theme.quiet)
                        VStack(alignment: .leading, spacing: 1) {
                            Text(volume.name).fontWeight(.medium).lineLimit(1)
                            Text("multflow ignores this drive").font(.system(size: 12)).foregroundStyle(Theme.quiet)
                        }
                        Spacer()
                        Button("Always detect") { model.alwaysDetect(volume) }.buttonStyle(FlowButton())
                            .accessibilityLabel("Always detect \(volume.name)")
                    }
                    .padding(.horizontal, 12).padding(.vertical, 10)
                    .surface()
                    .padding(.bottom, 8)
                }
            }
        }
    }

    private func camera(_ id: String) -> some View {
        let device = model.devices[id] ?? [:]
        let name = device["name"] ?? ""
        let kind = model.icon(id)
        return VStack(spacing: 0) {
            HStack(spacing: 12) {
                Menu {
                    ForEach(Glyph.devices, id: \.id) { choice in
                        Button(choice.label) { model.setDevice(id, "icon", choice.id) }
                    }
                } label: {
                    HStack(spacing: 8) {
                        DeviceTile(glyph: .device(kind))
                        Icon(.down, size: 14).foregroundStyle(Theme.quiet)
                    }
                    .contentShape(Rectangle())
                }
                .darkMenu()
                .accessibilityLabel("Icon for \(name)")
                .accessibilityValue(Glyph.devices.first { $0.id == kind }?.label ?? kind)
                EditField(model: model, id: id + "/name", label: "Camera name", value: name) {
                    model.setDevice(id, "name", $0)
                }
                .field()
                EditField(model: model, id: id + "/folder", label: "Folder for \(name)", value: device["folder"] ?? "") {
                    model.setDevice(id, "folder", $0)
                }
                .font(.system(size: 12, design: .monospaced))
                .field()
                remove("Remove \(name)") { model.removeDevice(id) }
            }
            .frame(height: 58)
            Theme.raised.frame(height: 1)
        }
    }

    // MARK: Parts

    private func subtitle(_ text: String) -> some View {
        Text(text).foregroundStyle(Theme.quiet).padding(.top, 4)
    }

    private func heading(_ text: String) -> some View {
        Text(text).fontWeight(.semibold).accessibilityAddTraits(.isHeader)
    }

    private func remove(_ label: String, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Icon(.x, size: 14).foregroundStyle(Theme.quiet).frame(width: 22, height: 28).contentShape(Rectangle())
        }
        .buttonStyle(.plain).accessibilityLabel(label).help(label)
    }

    /// A quiet "+ Add" that turns into a field.
    @ViewBuilder private func adder(_ id: String, _ title: String?, _ placeholder: String,
                                    _ commit: @escaping (String) -> Void) -> some View {
        if model.adding == id {
            EditField(model: model, id: id, label: placeholder, value: "", focus: true,
                      done: { if model.adding == id { model.adding = nil } },
                      commit: commit)
                .field().frame(width: 150)
        } else {
            Button {
                model.commit()
                model.adding = id
            } label: {
                HStack(spacing: 6) {
                    Icon(.plus, size: 15)
                    if let title { Text(title) }
                }
                .foregroundStyle(Theme.quiet).frame(minWidth: 22, minHeight: 28).contentShape(Rectangle())
            }
            .buttonStyle(.plain).accessibilityLabel(title ?? "Add \(placeholder.lowercased())")
        }
    }

    private func chips(_ key: String, _ placeholder: String) -> some View {
        Wrap {
            ForEach(model.list(key), id: \.self) { name in
                HStack(spacing: 2) {
                    Text(name).lineLimit(1)
                    remove("Remove \(name)") { model.change(key, model.list(key).filter { $0 != name }) }
                }
                .padding(.leading, 10).padding(.trailing, 2).frame(height: 28)
                .background(Theme.raised, in: RoundedRectangle(cornerRadius: 7))
            }
            adder(key, nil, placeholder) { model.add($0, to: key) }
        }
    }
}

/// A text field whose text reaches the model only on Return, on leaving it, or when the window closes.
private struct EditField: View {
    @ObservedObject var model: SettingsModel
    let id, label, value: String
    var focus = false
    var done: () -> Void = {}
    let commit: (String) -> Void
    @FocusState private var focused: Bool

    var body: some View {
        TextField(label, text: Binding(
            get: { model.editing.flatMap { $0.id == id ? $0.text : nil } ?? value },
            set: { model.type(id, $0, over: value, commit) }
        ))
        .focused($focused)
        .onSubmit { model.commit(); done() }
        .onChange(of: focused) { _, now in if !now { model.commit(); done() } }
        .onAppear { if focus { focused = true } }
        .accessibilityLabel(label)
    }
}

/// Chips on as many lines as they need, ending at the right edge.
private struct Wrap: Layout {

    private func lines(_ width: CGFloat, _ views: Subviews) -> [(items: [(Int, CGSize)], width: CGFloat)] {
        var lines: [(items: [(Int, CGSize)], width: CGFloat)] = []
        for (index, view) in views.enumerated() {
            var size = view.sizeThatFits(.unspecified)
            size.width = min(size.width, width)
            if let last = lines.last, last.width + 8 + size.width <= width {
                lines[lines.count - 1] = (last.items + [(index, size)], last.width + 8 + size.width)
            } else {
                lines.append(([(index, size)], size.width))
            }
        }
        return lines
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let all = lines(proposal.width ?? .infinity, subviews)
        return CGSize(width: all.map(\.width).max() ?? 0, height: max(CGFloat(all.count) * 36 - 8, 0))
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        for (number, line) in lines(bounds.width, subviews).enumerated() {
            var x = bounds.maxX - line.width
            for (index, size) in line.items {
                subviews[index].place(at: CGPoint(x: x, y: bounds.minY + CGFloat(number) * 36 + 14), anchor: .leading,
                                      proposal: ProposedViewSize(size))
                x += size.width + 8
            }
        }
    }
}

/// Saves an unfinished edit when the window closes, and reads again when it comes back.
private struct WindowWatch: NSViewRepresentable {
    let model: SettingsModel

    final class View: NSView {
        var model: SettingsModel?
        override func viewDidMoveToWindow() {
            NotificationCenter.default.removeObserver(self)
            guard let window else { return }
            // Opening Settings must not start editing the first camera's name.
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) { window.makeFirstResponder(nil) }
            for (name, action) in [(NSWindow.willCloseNotification, #selector(closing)),
                                   (NSWindow.didBecomeKeyNotification, #selector(returned))] {
                NotificationCenter.default.addObserver(self, selector: action, name: name, object: window)
            }
        }
        @objc private func closing() { model?.commit() }
        @objc private func returned() { model?.refresh() }
    }

    func makeNSView(context: Context) -> View {
        let view = View()
        view.model = model
        return view
    }
    func updateNSView(_ view: View, context: Context) { view.model = model }
}

extension View {
    /// A menu drawn only by its own label, with none of the system's button chrome.
    func darkMenu() -> some View {
        menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden).fixedSize()
    }
}
