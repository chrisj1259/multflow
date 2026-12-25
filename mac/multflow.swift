import AppKit
import SwiftUI
@preconcurrency import UserNotifications

// MARK: - App state shown by the panel and the Projects window

struct Copying {
    let path, name: String
    let icon: String?
    var done = 0.0, total = 0.0  // bytes
    var file = ""
    var percent: Int { total > 0 ? Int(min(100, max(0, done / total * 100))) : 0 }
}

struct Notice { let title, text: String }

/// The one Cache or Finish in progress. Kept here so closing the window never loses its result.
struct ProjectFlow {
    enum Stage { case busy(String), confirm(Int, Int64), done(String, String), failed(String, String) }
    let path, name: String
    var stage: Stage
}

// MARK: - App

@MainActor final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, ObservableObject,
                                    UNUserNotificationCenterDelegate {
    var note: String?
    private let snapshotDirectory = ProcessInfo.processInfo.environment["MULTFLOW_SNAPSHOT"]
    private var statusItem: NSStatusItem?
    private var updateTimer: Timer?
    private var availableUpdate: MacUpdate?
    private var checkingUpdates = false
    private var installingUpdate = false
    private let updateKey = Bundle.main.object(forInfoDictionaryKey: "MultflowUpdatePublicKey") as? String
    private let automaticUpdatePreference = "InstallUpdatesAutomatically"

    @Published var data: Snapshot?
    @Published var upload = Upload(files: 0, bytes: 0)
    @Published var overview: Overview?
    @Published var overviewError: String?
    @Published var scanError: String?
    @Published var copying: Copying?
    @Published var notice: Notice?
    @Published var flow: ProjectFlow?
    @Published var configured: Bool?  // nil: not asked yet, or the script could not say
    private var check: (window: NSWindow, sheet: NSWindow)?
    private var checking = false
    private var folderRetry: Timer?
    @Published var stranger: Stranger?

    private var announced = Set<String>()
    private var scanning = false, scanAgain = false
    private var loading = false, loadAgain = false
    private var scanTimers: [Timer] = []
    private var uploadTimer: Timer?, overviewTimer: Timer?

    private var importer: Process?
    private var importPath: String?
    private var importStarted = false, importCancelled = false, quitting = false

    private var panel: PanelWindow?
    private var monitors: [Any] = []
    private var importWindow: NSWindow?
    private var importModel: ImportModel?
    private var settingsWindow: NSWindow?
    private var settingsModel: SettingsModel?
    private var projectsWindow: NSWindow?
    private var revealing = false

    private var preferences: Preferences { data?.settings ?? Preferences() }

    // MARK: Launch

    func applicationDidFinishLaunching(_ notification: Notification) {
        if let note {
            var finished = false
            let quit: @MainActor () -> Void = { if !finished { finished = true; after(2) { exit(0) } } }
            post(note, then: quit)
            after(60) { if !finished { self.osascript(note, then: quit) } }
            return
        }
        NSApp.appearance = NSAppearance(named: .darkAqua)
        if let snapshotDirectory { takeSnapshots(snapshotDirectory) }
        NSApp.mainMenu = editMenu()
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        item.button?.target = self
        item.button?.action = #selector(togglePanel)
        item.button?.sendAction(on: [.leftMouseDown, .rightMouseDown])
        statusItem = item
        refresh()
        if updateKey != nil {
            after(60) { self.checkForUpdate(interactive: false) }
            updateTimer = after(15 * 60, repeats: true) { self.pollForUpdates() }
        }

        let center = NSWorkspace.shared.notificationCenter
        for name in [NSWorkspace.didMountNotification, NSWorkspace.didUnmountNotification,
                     NSWorkspace.didRenameVolumeNotification] {
            center.addObserver(forName: name, object: nil, queue: nil) { note in
                let mounted = note.name == NSWorkspace.didMountNotification
                onMain { self.volumesChanged(mounted: mounted) }
            }
        }
        // Switching to another app (Cmd-Tab) closes the panel like a click outside does.
        center.addObserver(forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: nil) { note in
            let other = (note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication)?
                .processIdentifier != ProcessInfo.processInfo.processIdentifier
            onMain { if other { self.closePanel() } }
        }
        if Bundle.main.bundleIdentifier != nil { UNUserNotificationCenter.current().delegate = self }
        DistributedNotificationCenter.default().addObserver(forName: reopenName, object: nil, queue: nil) { _ in
            onMain { self.reveal() }
        }
        Script.connection { state, error in
            self.configured = state?.configured
            self.stranger = state?.stranger
            if let error { fputs("connection: \(error)\n", stderr) }
            if state?.configured == false {
                self.showSettings()  // once per launch: nothing works before this
            } else {
                self.refreshOverview()
                self.scan()
                self.checkFolders(launch: true)
                if launchedByUser { self.reveal() }
            }
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows: Bool) -> Bool {
        if note == nil { reveal() }
        return false
    }

    private func reveal() {
        if let window = [importWindow, settingsWindow, projectsWindow].compactMap({ $0 }).first(where: \.isVisible) {
            return show(window)
        }
        revealing = true
        refresh()
        // The item needs a moment on screen before the panel can be placed under it.
        after(0.4) {
            self.openPanel()
            self.revealing = false
            self.refresh()
        }
    }

    private func editMenu() -> NSMenu {
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        edit.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        let main = NSMenu()
        let holder = NSMenuItem()
        holder.submenu = edit
        main.addItem(holder)
        return main
    }

    // MARK: Scanning

    private func volumesChanged(mounted: Bool) {
        scanTimers.forEach { $0.invalidate() }
        scanTimers = (mounted ? [1, 4] : [1]).map { after($0) { self.scan() } }
    }

    private func scan() {
        if configured == false { return }
        if scanning { scanAgain = true; return }
        scanning = true
        Script.cards { data, error in
            self.scanning = false
            self.scanError = error
            if let data { self.apply(data) } else if let error { fputs("cards: \(error)\n", stderr) }
            if self.scanAgain { self.scanAgain = false; self.scan() }
        }
    }

    private func apply(_ new: Snapshot) {
        let first = data == nil
        data = new
        settingsModel?.others = new.others
        // Two cards can report the same id.
        let key = { (card: Card) in card.path + "\n" + card.id }
        let fresh = new.cards.filter { !announced.contains(key($0)) }
        announced = Set(new.cards.map(key))
        setUpload(new.upload)
        let action = preferences.card_action
        // A card that is already in at launch is only announced, never opened.
        let opened = action == "import" && !first && importer == nil && importWindow?.isVisible != true
            ? fresh.first?.path : nil
        if action != "none" {
            for card in fresh where card.path != opened { post("\(card.name) connected: \(card.summary)", card: card.path) }
        }
        if let opened { openImport(opened) }
    }

    private func setUpload(_ new: Upload) {
        // What was uploading is on the PC now, so the cards' "new" counts have changed.
        if upload.files > 0 && new.files == 0 { scan() }
        upload = new
        if new.files == 0 {
            uploadTimer?.invalidate()
            uploadTimer = nil
        } else if uploadTimer == nil {
            var polling = false
            uploadTimer = after(10, repeats: true) {
                if polling { return }
                polling = true
                Script.run(Script.card, ["--upload"]) { result in
                    polling = false
                    if result.status == 0, let new = try? JSONDecoder().decode(Upload.self, from: result.out) {
                        self.setUpload(new)
                    }
                }
            }
        }
        refresh()
    }

    /// Runs in the background (it may ask the PC); the views keep showing the last answer.
    private func refreshOverview() {
        if configured == false { return }
        Script.connection { state, _ in if let state { self.stranger = state.stranger } }
        if loading { loadAgain = true; return }
        loading = true
        Script.overview { overview, error in
            self.loading = false
            if let overview { self.overview = overview }
            self.overviewError = error
            if self.loadAgain { self.loadAgain = false; self.refreshOverview() }
        }
    }

    private func watchOverview() {
        refreshOverview()
        if overviewTimer != nil { return }
        overviewTimer = after(10, repeats: true) {
            if self.panel?.isVisible == true || self.projectsWindow?.isVisible == true { return self.refreshOverview() }
            self.overviewTimer?.invalidate()
            self.overviewTimer = nil
        }
    }

    // MARK: Status item and panel

    private func refresh() {
        guard let item = statusItem, let button = item.button else { return }
        let importing = importer != nil
        let (symbol, description) = notice != nil ? ("exclamationmark.triangle.fill", "multflow: \(notice!.title)")
            : importing ? ("arrow.down.circle.fill", "multflow: copying")
            : upload.files > 0 ? ("arrow.up.circle.fill", "multflow: uploading")
            : ("", "multflow")
        let image = symbol.isEmpty ? logo : NSImage(systemSymbolName: symbol, accessibilityDescription: description)
        image?.accessibilityDescription = description
        image?.isTemplate = true
        button.image = image
        button.title = importing ? " \(copying?.percent ?? 0)%" : ""
        button.imagePosition = importing ? .imageLeading : .imageOnly
        let window = [importWindow, settingsWindow, projectsWindow, panel].contains { $0?.isVisible == true }
        var busy = false
        if case .busy = flow?.stage { busy = true }
        item.isVisible = preferences.menu_icon == "always" || !(data?.cards.isEmpty ?? true)
            || !(data?.unreadable ?? []).isEmpty || importing
            || upload.files > 0 || notice != nil || window || busy || revealing
    }

    @objc private func togglePanel() {
        if updateKey != nil, let event = NSApp.currentEvent, event.type == .rightMouseDown,
           let button = statusItem?.button {
            closePanel()
            let menu = NSMenu()
            let check = menu.addItem(withTitle: "Check for Updates…", action: #selector(checkForUpdates), keyEquivalent: "")
            check.target = self
            let automatic = menu.addItem(withTitle: "Install Updates Automatically",
                                         action: #selector(toggleAutomaticUpdates), keyEquivalent: "")
            automatic.target = self
            automatic.state = UserDefaults.standard.bool(forKey: automaticUpdatePreference) ? .on : .off
            NSMenu.popUpContextMenu(menu, with: event, for: button)
            return
        }
        if panel?.isVisible == true { closePanel() } else { openPanel() }
    }

    // MARK: Release updates
    private var lastUpdateCheck = Date.distantPast

    private func pollForUpdates() {
        if Date().timeIntervalSince(lastUpdateCheck) >= 24 * 60 * 60 {
            checkForUpdate(interactive: false)
        } else if let update = availableUpdate,
                  UserDefaults.standard.bool(forKey: automaticUpdatePreference), canInstallUpdate(automatic: true) {
            installUpdate(update, automatic: true)
        }
    }

    @objc private func toggleAutomaticUpdates() {
        let defaults = UserDefaults.standard
        defaults.set(!defaults.bool(forKey: automaticUpdatePreference), forKey: automaticUpdatePreference)
        pollForUpdates()
    }

    @objc private func checkForUpdates() { checkForUpdate(interactive: true) }

    private func checkForUpdate(interactive: Bool) {
        guard let updateKey, !checkingUpdates, !installingUpdate,
              let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String else { return }
        checkingUpdates = true
        lastUpdateCheck = Date()
        Task {
            defer { checkingUpdates = false }
            do {
                let update = try await UpdateFeed.latest(publicKey: updateKey)
                availableUpdate = update.isNewer(than: version) ? update : nil
                guard let update = availableUpdate else {
                    if interactive { updateAlert("multflow is up to date", "Installed version: \(version)") }
                    return
                }
                if interactive {
                    let alert = NSAlert()
                    alert.messageText = "multflow \(update.version) is available"
                    alert.informativeText = "multflow will restart to finish the update."
                    alert.addButton(withTitle: "Install and Restart")
                    alert.addButton(withTitle: "Later")
                    NSApp.activate()
                    if alert.runModal() == .alertFirstButtonReturn { installUpdate(update, automatic: false) }
                } else if UserDefaults.standard.bool(forKey: automaticUpdatePreference) {
                    if canInstallUpdate(automatic: true) { installUpdate(update, automatic: true) }
                } else {
                    let defaults = UserDefaults.standard
                    if defaults.string(forKey: "LastUpdateNotice") != update.version {
                        defaults.set(update.version, forKey: "LastUpdateNotice")
                        post("multflow \(update.version) is available. Right-click the menu bar icon to update.")
                    }
                }
            } catch {
                if interactive { updateAlert("Could not check for updates", error.localizedDescription) }
            }
        }
    }

    private func canInstallUpdate(automatic: Bool) -> Bool {
        guard importer == nil, flow == nil, SettingsModel.pending == 0,
              settingsModel?.connection.changed != true, settingsModel?.connection.saving != true,
              importWindow?.isVisible != true, NSApp.modalWindow == nil else { return false }
        return !automatic || (upload.files == 0 && panel?.isVisible != true &&
            settingsWindow?.isVisible != true && projectsWindow?.isVisible != true)
    }

    private func installUpdate(_ update: MacUpdate, automatic: Bool) {
        guard !installingUpdate else { return }
        guard canInstallUpdate(automatic: automatic) else {
            if !automatic { updateAlert("multflow is busy", "Finish your changes or wait for the current operation, then try again.") }
            return
        }
        installingUpdate = true
        Task {
            defer { installingUpdate = false }
            do {
                let folder = try await UpdateFeed.stage(update)
                guard canInstallUpdate(automatic: automatic),
                      !automatic || UserDefaults.standard.bool(forKey: automaticUpdatePreference) else {
                    try? FileManager.default.removeItem(at: folder)
                    return
                }
                do {
                    try startUpdateInstaller(in: folder)
                } catch {
                    try? FileManager.default.removeItem(at: folder)
                    throw error
                }
                NSApp.terminate(nil)
            } catch {
                if automatic { post("multflow could not install the update. Check for updates to try again.") }
                else { updateAlert("Could not install the update", error.localizedDescription) }
            }
        }
    }

    private func startUpdateInstaller(in folder: URL) throws {
        let process = Process()
        let label = "local.multflow.update." + UUID().uuidString
        process.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        // A separate service survives the menu bar app exiting or being booted out.
        process.arguments = ["submit", "-l", label, "--", "/bin/zsh", "-c", """
            export HOME="$4"
            mkdir -p "$HOME/Library/Logs"
            "$1/Install multflow/install-app.sh" --after-exit "$2" > "$HOME/Library/Logs/multflow-update.log" 2>&1
            result=$?
            /bin/rm -r -- "$1"
            if (( result != 0 )); then
                /usr/bin/open "$HOME/Applications/multflow.app"
            fi
            /bin/launchctl remove "$3"
            """, "multflow-update", folder.path, String(ProcessInfo.processInfo.processIdentifier), label, NSHomeDirectory()]
        try process.run()
        process.waitUntilExit()
        guard process.terminationStatus == 0 else { throw UpdateError.unpack }
    }

    private func updateAlert(_ title: String, _ message: String) {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = message
        NSApp.activate()
        alert.runModal()
    }

    private func openPanel() {
        if panel?.isVisible == true { return }
        let screen = statusItem?.button?.window?.screen ?? NSScreen.main
        let panel = PanelWindow(PanelView(app: self, maxHeight: (screen?.visibleFrame.height ?? 800) - 16,
                                          projects: { self.showProjects() }, settings: { self.showSettings() }))
        panel.cancel = { self.closePanel() }
        self.panel = panel
        panel.place(under: statusItem?.button)
        panel.makeKeyAndOrderFront(nil)
        panel.orderFrontRegardless()
        let clicks: NSEvent.EventTypeMask = [.leftMouseDown, .rightMouseDown]
        monitors = [
            // Newer macOS can report the status item's own click as another app's.
            NSEvent.addGlobalMonitorForEvents(matching: clicks) { _ in
                onMain {
                    if self.statusItem?.button?.window?.frame.contains(NSEvent.mouseLocation) != true { self.closePanel() }
                }
            },
            NSEvent.addLocalMonitorForEvents(matching: clicks) { event in
                MainActor.assumeIsolated {
                    // The status item's own click is left to togglePanel.
                    if event.window !== self.panel, event.window !== self.statusItem?.button?.window { self.closePanel() }
                }
                return event
            },
        ].compactMap { $0 }
        refresh()
        watchOverview()
    }

    private func closePanel() {
        guard let panel else { return }
        monitors.forEach { NSEvent.removeMonitor($0) }
        monitors = []
        panel.orderOut(nil)
        self.panel = nil
        notice = nil  // it was on screen
        refresh()
    }

    func dismissNotice() {
        notice = nil
        refresh()
    }

    func quit() { NSApp.terminate(nil) }

    // MARK: Windows

    private func makeWindow(_ title: String, _ view: some View) -> NSWindow {
        let host = NSHostingController(rootView: view.themed())
        let window = NSWindow(contentViewController: host)
        window.title = title
        window.styleMask = [.titled, .closable]
        window.titlebarAppearsTransparent = true
        window.backgroundColor = NSColor(Theme.ground)
        window.appearance = NSAppearance(named: .darkAqua)
        window.isReleasedWhenClosed = false
        // Open where the user is, also over a full-screen app.
        window.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        window.delegate = self
        host.view.layoutSubtreeIfNeeded()
        window.setContentSize(host.view.fittingSize)
        window.center()
        return window
    }

    /// Must run inside the click that asked for it, or macOS keeps the window behind other apps.
    private func show(_ window: NSWindow) {
        NSApp.activate()
        window.makeKeyAndOrderFront(nil)
        window.orderFrontRegardless()
        closePanel()
        refresh()
    }

    func windowWillClose(_ notification: Notification) {
        let window = notification.object as? NSWindow
        if window === settingsWindow {
            folderRetry?.invalidate()
            settingsModel?.connection.stopTest()
            settingsModel?.closed = true
            settingsWindow = nil
            settingsModel = nil
        }
        // A closed window forgets its dialog, but never a script that is still running.
        if window === projectsWindow {
            if case .busy = flow?.stage {} else { flow = nil }
        }
        after(0.1) { self.refresh() }
    }

    func windowShouldClose(_ window: NSWindow) -> Bool {
        guard window === settingsWindow, let connection = settingsModel?.connection else { return true }
        if connection.saving { return false }  // a refusal must have somewhere to show
        if !connection.changed { return true }
        switch askUnsaved() {
        case .alertFirstButtonReturn:
            // Stays open until it is saved; a refusal shows on the page.
            settingsModel?.pane = "connection"
            connection.save { if $0 { window.close() } }
            return false
        case .alertSecondButtonReturn: return true
        default: return false
        }
    }

    private func askUnsaved() -> NSApplication.ModalResponse {
        let alert = NSAlert()
        alert.messageText = "Save the connection changes?"
        alert.addButton(withTitle: "Save")
        alert.addButton(withTitle: "Discard")
        alert.addButton(withTitle: "Cancel")
        NSApp.activate()
        return alert.runModal()
    }

    func useLibrary() {
        guard let stranger else { return }
        closePanel()
        ConnectionModel.useLibrary(stranger) { error in
            if let error {
                self.notice = Notice(title: "The library was not changed", text: error)
                self.refresh()
                return self.openPanel()
            }
            self.stranger = nil
            self.settingsModel?.connection.load()
            self.scan()
            self.refreshOverview()
        }
    }

    // MARK: Folder check

    /// Asks which folders are projects, at every launch until it is answered: a new setup files nothing before that.
    private func checkFolders(launch: Bool = false) {
        folderRetry?.invalidate()
        if check != nil || checking { return }
        checking = true
        Script.folders { found, error in
            self.checking = false
            if let error { fputs("folders: \(error)\n", stderr) }
            let waiting = found?.ready == false
            self.settingsModel?.connection.waiting = waiting && !launch
            if waiting {  // ask until the PC's first list is here
                self.folderRetry = after(launch ? 15 : 3) { self.checkFolders(launch: launch || self.settingsModel == nil) }
                return
            }
            guard let folders = found?.folders, !folders.isEmpty, self.check == nil else { return }
            if self.settingsWindow == nil { self.showProjects() }
            guard let window = self.settingsWindow ?? self.projectsWindow else { return }
            let model = FolderCheck(folders)
            let sheet = self.makeWindow("Projects", FolderCheckView(model: model))
            sheet.delegate = nil
            sheet.preventsApplicationTerminationWhenModal = false
            let end = {
                window.endSheet(sheet)
                self.check = nil
            }
            model.later = end
            model.confirmed = {
                end()
                self.scan()
                self.refreshOverview()
            }
            self.check = (window, sheet)
            self.show(window)
            window.beginSheet(sheet)
        }
    }

    func showSettings() {
        if let settingsWindow { return show(settingsWindow) }
        let model = SettingsModel(others: data?.others ?? [], select: configured == false ? "connection" : nil)
        model.configured = configured
        model.close = { self.settingsWindow?.performClose(nil); self.scan() }
        model.connected = {
            self.configured = true
            self.scan()
            self.refreshOverview()
            self.checkFolders()
        }
        model.saved = { self.scan() }
        model.strangerChanged = { self.stranger = $0 }
        settingsModel = model
        let new = makeWindow("Settings", SettingsView(model: model))
        settingsWindow = new
        show(new)
    }

    func showProjects() {
        if configured == false { return showSettings() }
        let window = projectsWindow ?? makeWindow("Projects", ProjectsView(app: self))
        projectsWindow = window
        show(window)
        watchOverview()
    }

    // MARK: Import

    func openImport(_ path: String) {
        guard importer == nil, let data, let card = data.cards.first(where: { $0.path == path }) else { return }
        importWindow?.close()
        let model = ImportModel(card: card, data: data)
        model.start = { self.startImport() }
        model.cancel = {
            self.cancelImport()
            self.importWindow?.close()
        }
        importModel = model
        let new = makeWindow("Import", ImportView(model: model))
        importWindow = new
        show(new)
    }

    private func startImport() {
        guard importer == nil, let model = importModel, model.complete else { return }
        model.error = nil
        model.starting = true
        importPath = model.card.path
        importStarted = false
        importCancelled = false
        copying = Copying(path: model.card.path, name: model.card.name, icon: model.card.icon)
        notice = nil
        var last: ImportLine?
        importer = Script.run(Script.card, ["--import"], input: model.request, line: { line in
            guard let step = try? JSONDecoder().decode(ImportLine.self, from: line) else { return }
            if step.result != nil { last = step }
            if let done = step.done, let total = step.total, total > 0 {
                self.copying?.done = done
                self.copying?.total = total
                self.copying?.file = step.file ?? ""
            }
            if !self.importStarted {
                self.importStarted = true
                self.importWindow?.close()
            }
            self.refresh()
        }, done: { result in
            self.importer = nil
            self.importPath = nil
            self.copying = nil
            model.starting = false
            if self.quitting { return }
            if let text = last?.result, result.status == 0 {
                self.importWindow?.close()
                self.post(text)
            } else if !self.importCancelled {
                let error = result.error ?? "The import ended without a result."
                fputs("import: \(error)\n", stderr)
                if !self.importStarted, self.importWindow?.isVisible == true {
                    model.error = error
                } else {
                    self.notice = Notice(title: "Import stopped", text: error)
                    self.post("Import failed: \(error)")
                }
            }
            self.refresh()
            self.scan()
        })
        refresh()
    }

    func cancelImport() {
        guard let importer, importer.isRunning else { return }
        importCancelled = true
        importer.terminate()
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if quitting { return .terminateLater }
        settingsModel?.commit()  // a half-typed field
        if importer != nil {
            let alert = NSAlert()
            alert.messageText = "Quit and cancel the import?"
            alert.informativeText = "Files already copied stay where they are."
            alert.addButton(withTitle: "Quit")
            alert.addButton(withTitle: "Cancel")
            closePanel()
            NSApp.activate()
            if alert.runModal() != .alertFirstButtonReturn { return .terminateCancel }
        }
        if let connection = settingsModel?.connection, connection.changed, !connection.saving {
            closePanel()
            switch askUnsaved() {
            case .alertFirstButtonReturn:
                // Quits again once saved; a refusal keeps the app open and shows why.
                connection.save { saved in
                    if saved { return NSApp.terminate(nil) }
                    self.settingsModel?.pane = "connection"
                    self.showSettings()
                }
                return .terminateCancel
            case .alertSecondButtonReturn: connection.discard()
            default: return .terminateCancel
            }
        }
        settingsModel?.connection.stopTest()
        settingsModel?.closed = true  // a save that fails from here on says so
        if importer == nil && SettingsModel.pending == 0 { return .terminateNow }
        quitting = true
        cancelImport()
        let limit = Date().addingTimeInterval(15)  // for the saves; the import is always waited for
        after(0.1, repeats: true) {
            let saved = SettingsModel.pending == 0 || (Date() > limit && NSApp.modalWindow == nil)
            if self.quitting && self.importer == nil && saved {
                self.quitting = false
                NSApp.reply(toApplicationShouldTerminate: true)
            }
        }
        return .terminateLater
    }

    func eject(_ path: String) {
        guard path != importPath else { return }
        DispatchQueue.global().async {
            do { try NSWorkspace.shared.unmountAndEjectDevice(at: URL(fileURLWithPath: path)) }
            catch {
                let message = error.localizedDescription
                onMain {
                    self.notice = Notice(title: "Could not eject", text: message)
                    self.refresh()
                    self.openPanel()
                }
            }
        }
    }

    // MARK: Cache and Finish

    func cache(_ project: Overview.Project) {
        guard flow == nil else { return }
        flow = ProjectFlow(path: project.path, name: project.name, stage: .busy("Asking to cache \(project.name)…"))
        run(["--resume", project.path], failure: "Could not cache \(project.name)") {
            .done("Caching \(project.name)", $0)
        }
    }

    func finish(_ project: Overview.Project) {
        guard flow == nil, stranger == nil else { return }
        flow = ProjectFlow(path: project.path, name: project.name, stage: .busy("Checking \(project.name)…"))
        run(["--size-json", project.path], failure: "Could not check \(project.name)") { output in
            struct Size: Decodable { let files: Int; let bytes: Int64 }
            guard let size = try? JSONDecoder().decode(Size.self, from: Data(output.utf8)) else {
                return .failed("Could not check \(project.name)", "multflow could not read its own answer. Install it again.")
            }
            return .confirm(size.files, size.bytes)
        }
    }

    func confirmFinish() {
        // An import may have started since the dialog opened.
        guard copying == nil, stranger == nil, let flow, case .confirm(let files, let bytes) = flow.stage else { return }
        self.flow?.stage = .busy("Checking every file against your PC. This can take a few minutes.")
        run(["--finish", flow.path, String(files), String(bytes)], failure: "Could not finish \(flow.name)") { output in
            let cleared = output.firstMatch(of: #/Cleared ([\d.]+) GB/#).flatMap { Double($0.1) }
            return .done("\(flow.name) is finished", cleared.map {
                String(format: "%.1f GB freed. Choose Cache any time to bring the full-size files back.", $0)
            } ?? output)
        }
    }

    func endFlow() {
        flow = nil
        refresh()
    }

    private func run(_ arguments: [String], failure: String,
                     then: @escaping @MainActor (String) -> ProjectFlow.Stage) {
        refresh()
        Script.run(Script.sync, arguments) { result in
            if let error = result.error {
                self.flow?.stage = .failed(failure, error)
            } else {
                self.flow?.stage = then(String(decoding: result.out, as: UTF8.self)
                    .trimmingCharacters(in: .whitespacesAndNewlines))
            }
            // Closed while it ran: say how it ended.
            if self.projectsWindow?.isVisible != true {
                switch self.flow?.stage {
                case .done(let title, _), .failed(let title, _): self.post("\(title). Open Projects for details.")
                default: break
                }
            }
            self.refreshOverview()
            self.scan()
            self.refresh()
        }
    }

    // MARK: Notifications

    private func post(_ text: String, card: String? = nil, then: (@MainActor () -> Void)? = nil) {
        guard Bundle.main.bundleIdentifier != nil else { return osascript(text, then: then) }
        let center = UNUserNotificationCenter.current()
        center.delegate = self
        center.requestAuthorization(options: [.alert, .sound]) { granted, _ in
            guard granted else { return onMain { self.osascript(text, then: then) } }
            let content = UNMutableNotificationContent()
            content.title = "multflow"
            content.body = text
            if let card { content.userInfo = ["card": card] }
            center.add(UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil)) { error in
                onMain {
                    if error != nil { self.osascript(text, then: then) } else { then?() }
                }
            }
        }
    }

    private func osascript(_ text: String, then: (@MainActor () -> Void)?) {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        process.arguments = ["-e", "on run argv", "-e", "display notification (item 1 of argv) with title \"multflow\"",
                             "-e", "end run", "--", text]
        process.terminationHandler = { _ in onMain { then?() } }
        do { try process.run() } catch { then?() }
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                            withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) {
        done([.banner, .sound])
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                            withCompletionHandler done: @escaping () -> Void) {
        let path = response.notification.request.content.userInfo["card"] as? String
        onMain {
            // Never throw away a form that is already filled in.
            if let window = self.importWindow, window.isVisible { self.show(window) }
            else if let path { self.openImport(path) }
        }
        done()
    }

    // MARK: Test mode (MULTFLOW_SNAPSHOT): draw every screen with sample data to PNG and exit.

    private func takeSnapshots(_ directory: String) -> Never {
        func save(_ name: String, _ view: some View) {
            render(view.themed(), to: "\(directory)/\(name).png")
        }
        func panel(_ name: String) {
            render(PanelView(app: self, projects: {}, settings: {}), to: "\(directory)/panel-\(name).png")
        }
        overview = Sample.overview(panel: true)
        data = Sample.snapshot([Sample.camera, Sample.action])
        panel("card")
        copying = Copying(path: Sample.camera.path, name: "a6400", icon: "mirrorless", done: 0.31e9, total: 0.5e9, file: "C0112.MP4")
        data = Sample.snapshot([Sample.camera])
        panel("copying")
        copying = nil
        data = Sample.snapshot([])
        upload = Upload(files: 8, bytes: 1_200_000_000)
        panel("uploading")
        upload = Upload(files: 0, bytes: 0)
        panel("idle")
        overview = Sample.overview(panel: true, connected: false)
        notice = Notice(title: "Import stopped",
                        text: "The card was removed after 12 of 20 clips. Those 12 are safe.")
        panel("error")
        notice = nil

        overview = Sample.overview()
        save("projects", ProjectsView(app: self))
        save("projects-finished", ProjectsView(app: self, finished: true))
        flow = ProjectFlow(path: "a", name: "Coast drive", stage: .confirm(80, 42_100_000_000))
        save("projects-confirm", ProjectsView(app: self))
        flow?.stage = .done("Coast drive is finished",
                            "42.1 GB freed. Choose Cache any time to bring the full-size files back.")
        save("projects-done", ProjectsView(app: self))
        flow = nil

        data = Sample.snapshot([Sample.camera])
        let importing = ImportModel(card: Sample.camera, data: data!)
        importing.select("projects/video/2026/Night market")
        save("import", ImportView(model: importing))
        for tab in ["connection", "general", "organization", "cameras", "storage"] {
            save("settings-\(tab)", SettingsView(model: SettingsModel.sample(select: tab)))
        }
        for kind in ["testing", "failed"] {
            save("settings-connection-\(kind)",
                 SettingsView(model: SettingsModel.sample(select: "connection", ConnectionModel.sample(kind))))
        }
        save("settings-connection-stranger", SettingsView(model: SettingsModel.sample(
            select: "connection", ConnectionModel.sample("stranger"))))
        stranger = ConnectionModel.sampleStranger
        overview = Sample.overview(panel: true)
        data = Sample.snapshot([Sample.camera])
        panel("stranger")
        save("projects-stranger", ProjectsView(app: self))
        stranger = nil
        save("folders-check", FolderCheckView(model: FolderCheck.sample()))
        configured = false
        data = nil
        overview = nil
        panel("setup")
        exit(0)
    }

    private func render(_ view: some View, to path: String) {
        let host = NSHostingView(rootView: view)
        host.frame = NSRect(origin: .zero, size: host.fittingSize)
        let window = NSWindow(contentRect: host.frame, styleMask: [.borderless], backing: .buffered, defer: false)
        window.isOpaque = false
        window.backgroundColor = .clear
        window.contentView = host
        RunLoop.current.run(until: Date().addingTimeInterval(0.3))
        let size = host.bounds.size
        guard let image = NSBitmapImageRep(
            bitmapDataPlanes: nil, pixelsWide: Int(size.width * 2), pixelsHigh: Int(size.height * 2),
            bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
            colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0) else { return }
        image.size = size
        host.cacheDisplay(in: host.bounds, to: image)
        try? image.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: path))
    }
}

private let reopenName = Notification.Name((Bundle.main.bundleIdentifier ?? "local.multflow.app") + ".reopen")
// Finder and Spotlight launches get an "application.…" service name; the LaunchAgent does not.
private let launchedByUser = ProcessInfo.processInfo.environment["XPC_SERVICE_NAME"]?.hasPrefix("application.") == true

@main enum Multflow {
    @MainActor static let delegate = AppDelegate()

    @MainActor static func main() {
        signal(SIGPIPE, SIG_IGN)
        let environment = ProcessInfo.processInfo.environment
        if let note = environment["MULTFLOW_NOTE"], !note.isEmpty {
            delegate.note = note
        } else if environment["MULTFLOW_SNAPSHOT"] == nil {
            // A lock file, not the running-app list: note instances share the bundle ID and must not count.
            let id = Bundle.main.bundleIdentifier ?? "local.multflow.app"
            let lock = open(NSTemporaryDirectory() + id + ".lock", O_CREAT | O_RDWR | O_CLOEXEC, 0o600)
            if lock >= 0, flock(lock, LOCK_EX | LOCK_NB) != 0 {
                if launchedByUser {
                    DistributedNotificationCenter.default().postNotificationName(reopenName, object: nil, deliverImmediately: true)
                }
                exit(0)
            }
        }
        let app = NSApplication.shared
        app.setActivationPolicy(.accessory)
        app.delegate = delegate
        app.run()
    }
}
