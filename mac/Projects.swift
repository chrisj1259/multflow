import SwiftUI

// MARK: - Projects window

struct ProjectsView: View {
    @ObservedObject var app: AppDelegate
    @State private var finished: Bool
    @State private var search = ""

    init(app: AppDelegate, finished: Bool = false) {
        self.app = app
        _finished = State(initialValue: finished)
    }

    private static let importing = "Wait for the import to finish first."
    private var all: [Overview.Project] { app.overview?.projects ?? [] }
    private var shown: [Overview.Project] {
        all.filter { $0.active != finished
            && (search.isEmpty || "\($0.group) \($0.name)".localizedCaseInsensitiveContains(search)) }
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                HStack(spacing: 0) {
                    tab("On this Mac", false)
                    tab("On your PC", true)
                }
                .padding(2).background(Theme.surface, in: RoundedRectangle(cornerRadius: 8))
                Spacer()
                HStack(spacing: 8) {
                    Icon(.search, size: 15)
                    // Drawn by hand: a plain field's own placeholder ignores the quiet colour.
                    ZStack(alignment: .leading) {
                        if search.isEmpty { Text("Search").accessibilityHidden(true) }
                        TextField("", text: $search).textFieldStyle(.plain).foregroundStyle(Theme.text)
                            .accessibilityLabel("Search projects")
                    }
                }
                .foregroundStyle(Theme.quiet).padding(.horizontal, 10).frame(width: 190, height: 32)
                .background(Theme.raised, in: RoundedRectangle(cornerRadius: 8))
            }
            .padding(EdgeInsets(top: 14, leading: 20, bottom: 16, trailing: 20))
            line
            ScrollView {
                LazyVStack(spacing: 0) {
                    notes
                    ForEach(shown) { row($0) }
                    if shown.isEmpty {
                        Text(app.overview == nil ? (app.overviewError == nil ? "Loading projects…" : "")
                             : !search.isEmpty ? "No projects match your search"
                             : finished ? "Nothing else on your PC" : "No projects on this Mac")
                            .foregroundStyle(Theme.quiet).padding(32)
                    }
                    if !finished && search.isEmpty { kept }
                }
            }
        }
        .disabled(app.flow != nil)
        .accessibilityHidden(app.flow != nil)
        .overlay { if let flow = app.flow { dialog(flow) } }
        .frame(width: 680, height: 398)  // 430 with the title bar
    }

    private var line: some View { Rectangle().fill(Theme.raised).frame(height: 1) }

    private func tab(_ title: String, _ value: Bool) -> some View {
        Button { finished = value } label: {
            HStack(spacing: 6) {
                Text(title)
                Text("\(all.filter { $0.active != value }.count)").foregroundStyle(Theme.quiet).monospacedDigit()
            }
            .fontWeight(.medium).foregroundStyle(finished == value ? Theme.text : Theme.quiet)
            .padding(.horizontal, 12).frame(height: 28)
            .background(finished == value ? Theme.line : .clear, in: RoundedRectangle(cornerRadius: 6))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain).accessibilityAddTraits(finished == value ? .isSelected : [])
    }

    @ViewBuilder private var notes: some View {
        let problems = (app.overview?.connected == false ? ["The PC is not reachable."]
                        : app.overview?.mounted == false ? ["Shared folder not connected."] : [])
            + (app.overview?.problems ?? []) + [app.stranger?.message, app.overviewError].compactMap { $0 }
        let waiting = app.overview?.waiting ?? 0
        ForEach(Array(problems.enumerated()), id: \.offset) { _, problem in
            note(.warn, problem, Theme.danger)
        }
        if waiting > 0 {
            note(.up, "\(waiting) file\(waiting == 1 ? "" : "s") on this Mac still to upload to your PC", Theme.quiet)
        }
    }

    private func note(_ glyph: Glyph, _ text: String, _ color: Color) -> some View {
        VStack(spacing: 0) {
            HStack(alignment: .top, spacing: 10) {
                Icon(glyph, size: 16)
                Text(text).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
            }
            .foregroundStyle(color).padding(.horizontal, 20).padding(.vertical, 10)
            line
        }
    }

    private func row(_ project: Overview.Project) -> some View {
        VStack(spacing: 0) {
            HStack(spacing: 20) {
                VStack(alignment: .leading, spacing: 1) {
                    Text(project.name).font(.system(size: 14, weight: .semibold))
                    if !project.group.isEmpty {
                        Text(project.group).font(.system(size: 12)).foregroundStyle(Theme.quiet)
                    }
                }
                .lineLimit(1).truncationMode(.middle).help(project.path)
                .frame(maxWidth: .infinity, alignment: .leading)
                .accessibilityElement(children: .combine)
                VStack(alignment: .leading, spacing: 7) {
                    // A stub of blue shows that a project with nothing ready yet is still moving.
                    if !finished { ProgressLine(value: max(project.progress, 0.03)) }
                    Text(!finished ? project.status() : project.files == 0 ? "Not found on your PC"
                         : project.clips > 0 && project.proxiesDone ? "On your PC, proxies here" : "On your PC")
                        .font(.system(size: 12)).monospacedDigit().foregroundStyle(Theme.quiet).lineLimit(1)
                }
                .frame(width: 150, alignment: .leading)
                Text(finished ? "" : gigabytes(project.local_bytes)).monospacedDigit().foregroundStyle(Theme.quiet)
                    .lineLimit(1).minimumScaleFactor(0.8).frame(width: 64, alignment: .trailing)
                if finished && project.files == 0 {
                    Color.clear.frame(width: 76, height: 1)  // keeps the columns lined up
                } else {
                    // The tooltip sits outside the button: a disabled one does not show its own.
                    HStack {
                        Button { finished ? app.cache(project) : app.finish(project) } label: {
                            Text(finished ? "Cache" : "Finish").frame(width: 48)
                        }
                        .buttonStyle(FlowButton())
                        .disabled(!finished && (app.copying != nil || app.stranger != nil))
                        .accessibilityLabel("\(finished ? "Cache" : "Finish") \(project.name), \(project.group)")
                        .accessibilityHint(!finished && app.copying != nil ? Self.importing : "")
                    }
                    .help(!finished && app.copying != nil ? Self.importing : "")
                }
            }
            .padding(.horizontal, 20).padding(.vertical, 13)
            line
        }
    }

    private var kept: some View {
        ForEach(Array((app.overview?.keep ?? []).enumerated()), id: \.offset) { _, kept in
            HStack {
                Text("\((kept.name as NSString).lastPathComponent) stays on this Mac").lineLimit(1)
                Spacer()
                Text(gigabytes(kept.local_bytes)).monospacedDigit()
            }
            .foregroundStyle(Theme.quiet).padding(.horizontal, 20).padding(.vertical, 14)
        }
    }

    // MARK: Cache and Finish dialogs

    private func dialog(_ flow: ProjectFlow) -> some View {
        ZStack {
            Color.black.opacity(0.6)
            VStack(alignment: .leading, spacing: 0) {
                switch flow.stage {
                case .busy(let message):
                    HStack(spacing: 12) {
                        ProgressView().controlSize(.small)
                        Text(message).fixedSize(horizontal: false, vertical: true)
                    }
                    .accessibilityElement(children: .combine)
                case .confirm(let files, let bytes):
                    confirm(flow.name, files, bytes)
                case .done(let title, let message):
                    result(title, message, button: "Done", color: Theme.quiet)
                case .failed(let title, let message):
                    result(title, message, button: "Close", color: Theme.danger)
                }
            }
            .frame(width: 332, alignment: .leading)
            .padding(24)
            .background(Theme.ground, in: RoundedRectangle(cornerRadius: 14))
            .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(Theme.line))
            .accessibilityAddTraits(.isModal)
        }
    }

    private func title(_ text: String) -> some View {
        Text(text).font(.system(size: 18, weight: .semibold)).lineLimit(2)
            .fixedSize(horizontal: false, vertical: true).accessibilityAddTraits(.isHeader)
    }

    @ViewBuilder private func confirm(_ name: String, _ files: Int, _ bytes: Int64) -> some View {
        title("Finish \(name)?")
        Text(gigabytes(bytes)).font(.system(size: 30, weight: .semibold)).monospacedDigit()
            .padding(.top, 14).padding(.bottom, 2)
        Text("freed on this Mac, from \(files) file\(files == 1 ? "" : "s")").foregroundStyle(Theme.quiet)
        VStack(alignment: .leading, spacing: 9) {
            ForEach(["Every file is checked against your PC first", "Your PC keeps all originals and proxies"], id: \.self) { text in
                HStack(spacing: 10) {
                    Icon(.check, size: 16)
                    Text(text).foregroundStyle(Theme.quiet)
                }
            }
        }
        .padding(.top, 20)
        Text(app.copying == nil ? "Quit Resolve before you start." : Self.importing).padding(.top, 16)
        HStack(spacing: 8) {
            Spacer()
            Button("Cancel") { app.endFlow() }.buttonStyle(FlowButton()).keyboardShortcut(.cancelAction)
            // No shortcut on purpose: Return must never clear files.
            Button("Finish project") { app.confirmFinish() }.buttonStyle(FlowButton(kind: .danger))
                .disabled(app.copying != nil || app.stranger != nil)
        }
        .padding(.top, 24)
    }

    @ViewBuilder private func result(_ heading: String, _ message: String, button: String, color: Color) -> some View {
        title(heading)
        Group {
            if message.count > 300 {
                ScrollView { full(message, color) }.frame(height: 180)
            } else {
                full(message, color)
            }
        }
        .padding(.top, 6)
        HStack {
            Spacer()
            Button(button) { app.endFlow() }.buttonStyle(FlowButton(kind: .primary)).keyboardShortcut(.cancelAction)
        }
        .padding(.top, 20)
    }

    private func full(_ message: String, _ color: Color) -> some View {
        Text(message).foregroundStyle(color).textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true).frame(maxWidth: .infinity, alignment: .leading)
    }
}
