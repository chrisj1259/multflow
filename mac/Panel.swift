import AppKit
import SwiftUI

// MARK: - The panel under the menu bar icon

final class PanelWindow: NSPanel {
    var cancel: () -> Void = {}
    private var top = NSPoint.zero
    private var screenFrame = NSRect.zero

    init(_ view: PanelView) {
        super.init(contentRect: NSRect(x: 0, y: 0, width: 320, height: 200),
                   styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        isOpaque = false
        backgroundColor = .clear
        hasShadow = true
        level = .popUpMenu
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        isReleasedWhenClosed = false
        hidesOnDeactivate = false
        appearance = NSAppearance(named: .darkAqua)
        setAccessibilityLabel("multflow")
        // The view reports its own height, so the panel follows it while it is open.
        let host = NSHostingView(rootView: AnyView(view.onGeometryChange(for: CGSize.self) { $0.size }
            action: { [weak self] size in onMain { self?.fit(size) } }))
        host.sizingOptions = []
        contentView = host
        setContentSize(NSHostingView(rootView: view).fittingSize)
    }

    override var canBecomeKey: Bool { true }
    // Caught here: cancelOperation only arrives if the focused view passes Esc on.
    override func sendEvent(_ event: NSEvent) {
        if event.type == .keyDown && event.keyCode == 53 { cancel() } else { super.sendEvent(event) }
    }

    /// Under the status item, or at the top right when macOS has no room to show the item.
    func place(under button: NSStatusBarButton?) {
        let item = button?.window.flatMap { window in window.screen.map { (window.frame, $0.visibleFrame) } }
        screenFrame = item?.1 ?? NSScreen.main?.visibleFrame ?? .zero
        top = NSPoint(x: item?.0.midX ?? screenFrame.maxX, y: min(item?.0.minY ?? screenFrame.maxY, screenFrame.maxY) - 6)
        fit(frame.size)
    }

    private func fit(_ size: CGSize) {
        let x = min(max(top.x - size.width / 2, screenFrame.minX + 8), screenFrame.maxX - size.width - 8)
        setFrame(NSRect(x: x, y: top.y - size.height, width: size.width, height: size.height), display: true)
        invalidateShadow()
    }
}

struct PanelView: View {
    @ObservedObject var app: AppDelegate
    var maxHeight = CGFloat.infinity  // the screen's
    let projects: () -> Void
    let settings: () -> Void

    private var cards: [Card] { app.data?.cards ?? [] }
    private var problems: [String] { (app.overview?.problems ?? []) + [app.overviewError, app.scanError].compactMap { $0 } }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            // Header and footer always stay; only the middle scrolls on a short screen.
            Capped(height: maxHeight - 100) {
                ScrollView {
                    VStack(alignment: .leading, spacing: 0) {
                        if app.configured == false {
                            setup.padding(.horizontal, 10).padding(.bottom, 10)
                        } else {
                            tiles.padding(.horizontal, 10)
                            list
                        }
                    }
                }
            }
            Rectangle().fill(Theme.raised).frame(height: 1)
            footer
        }
        .frame(width: 320)
        .fixedSize(horizontal: false, vertical: true)
        .themed()
        .clipShape(RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).strokeBorder(Theme.line).allowsHitTesting(false))
    }

    private var header: some View {
        let connected = app.overview?.connected
        let unmounted = connected == true && app.overview?.mounted == false
        let color = connected == false || unmounted ? Theme.danger : Theme.quiet
        return HStack(spacing: 9) {
            Mark(height: 15)
            Text("multflow").fontWeight(.semibold)
            Spacer()
            HStack(spacing: 6) {
                if app.configured == false {
                    Text("Not set up")
                } else if let connected {
                    Circle().fill(connected && !unmounted ? Theme.text : Theme.danger).frame(width: 7, height: 7)
                    Text(unmounted ? "Shared folder not connected" : connected ? "PC connected" : "PC not reachable")
                } else {
                    Text(app.overviewError == nil ? "Checking the PC…" : "PC status unknown")
                }
            }
            .font(.system(size: 12)).foregroundStyle(color)
            .accessibilityElement(children: .combine)
        }
        .padding(EdgeInsets(top: 14, leading: 16, bottom: 12, trailing: 16))
    }

    private var setup: some View {
        tile {
            heading(.link, Theme.text, "Set up multflow", "Connect your storage computer to start.")
            Button("Set up", action: settings).buttonStyle(FlowButton(kind: .primary, wide: true))
                .accessibilityLabel("Set up multflow").padding(.top, 12)
        }
    }

    private var tiles: some View {
        VStack(spacing: 8) {
            if let notice = app.notice { error(notice) }
            if let stranger = app.stranger {
                tile {
                    heading(.warn, Theme.danger, "Different library", stranger.message)
                    Button("Use this library") { app.useLibrary() }.buttonStyle(FlowButton(wide: true)).padding(.top, 12)
                }
            }
            if let copying = app.copying { progress(copying) }
            // The card being copied is already the tile above.
            let shown = cards.filter { $0.path != app.copying?.path }
            // One white button per screen.
            let main = app.notice == nil && app.copying == nil && app.stranger == nil ? shown.first { $0.new_count > 0 }?.path : nil
            ForEach(shown, id: \.path) { card($0, main: $0.path == main) }
            let unreadable = app.data?.unreadable ?? []
            ForEach(Array(unreadable.enumerated()), id: \.offset) { _, name in
                tile { heading(.warn, Theme.danger, "Can't read \(name)", "Eject it and connect it again.") }
            }
            if app.upload.files > 0 { uploading }
            if cards.isEmpty && unreadable.isEmpty && app.copying == nil && app.upload.files == 0 && app.notice == nil {
                tile {
                    heading(.card, Color(hex: 0x6B6B73), app.data == nil ? "Looking for cards…" : "No card connected",
                            app.data == nil ? "" : "Plug one in to import")
                }
            }
        }
    }

    private func tile(@ViewBuilder _ content: () -> some View) -> some View {
        VStack(alignment: .leading, spacing: 0, content: content)
            .frame(maxWidth: .infinity, alignment: .leading).padding(12).surface()
    }

    private func heading(_ glyph: Glyph, _ color: Color, _ title: String, _ detail: String) -> some View {
        HStack(spacing: 12) {
            DeviceTile(glyph: glyph, color: color)
            VStack(alignment: .leading, spacing: 1) {
                Text(title).font(.system(size: 14, weight: .semibold)).lineLimit(1).truncationMode(.middle).help(title)
                if !detail.isEmpty {
                    Text(detail).monospacedDigit().foregroundStyle(Theme.quiet)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .accessibilityElement(children: .combine)
    }

    private func card(_ card: Card, main: Bool) -> some View {
        let detail = card.new_count > 0
            ? card.summary
            : card.count > 0 ? "Nothing new" : "No clips"
        return tile {
            heading(Glyph.device(card.icon), Theme.text, card.name, detail)
            HStack(spacing: 8) {
                Button(card.new_count == 0 && card.count > 0 ? "Import again" : "Import") { app.openImport(card.path) }
                    .buttonStyle(FlowButton(kind: main ? .primary : .secondary, wide: true))
                    .accessibilityLabel("Import from \(card.name)")
                IconButton(glyph: .eject, label: "Eject \(card.name)", filled: true) { app.eject(card.path) }
            }
            .disabled(app.copying != nil)
            .padding(.top, 12)
        }
    }

    private func progress(_ copying: Copying) -> some View {
        tile {
            heading(Glyph.device(copying.icon), Theme.text, "Copying from \(copying.name)",
                    copying.total > 0 ? "\(gigabytes(Int64(copying.done))) of \(gigabytes(Int64(copying.total)))" : "Starting…")
            ProgressLine(value: Double(copying.percent) / 100).padding(.top, 14)
            HStack {
                Text(copying.file).font(.system(size: 12, design: .monospaced)).foregroundStyle(Theme.quiet)
                    .lineLimit(1).truncationMode(.middle)
                Spacer()
                Text("\(copying.percent)%").fontWeight(.medium).monospacedDigit()
            }
            .padding(.top, 8)
            Button("Cancel") { app.cancelImport() }.buttonStyle(FlowButton(wide: true))
                .accessibilityLabel("Cancel import").padding(.top, 12)
        }
    }

    private var uploading: some View {
        tile {
            heading(.up, Theme.accent, "Sending to your PC",
                    "\(app.upload.files) file\(app.upload.files == 1 ? "" : "s"), \(gigabytes(app.upload.bytes)) left")
            Text("You can edit now. Keep the card’s files until this is done.")
                .font(.system(size: 12)).foregroundStyle(Theme.quiet)
                .fixedSize(horizontal: false, vertical: true).padding(.top, 10)
        }
    }

    private func error(_ notice: Notice) -> some View {
        tile {
            heading(.warn, Theme.danger, notice.title, notice.text.count > 160 ? "" : notice.text)
            if notice.text.count > 160 {
                ScrollView {
                    Text(notice.text).foregroundStyle(Theme.quiet).textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .frame(height: 110).padding(.top, 10)
            }
            Button("Dismiss") { app.dismissNotice() }.buttonStyle(FlowButton(kind: .primary, wide: true)).padding(.top, 12)
        }
    }

    private var list: some View {
        let active = app.overview?.projects.filter(\.active) ?? []
        let waiting = app.upload.files == 0 ? app.overview?.waiting ?? 0 : 0
        return VStack(alignment: .leading, spacing: 0) {
            Text(app.overview == nil ? (app.overviewError == nil ? "Loading projects…" : "Projects")
                 : active.isEmpty ? "No projects on this Mac" : "Projects on this Mac")
                .font(.system(size: 12)).foregroundStyle(Theme.quiet).padding(.bottom, 2)
            ForEach(active.prefix(4)) { project in
                VStack(spacing: 6) {
                    HStack(spacing: 8) {
                        Text(project.name).fontWeight(.medium).lineLimit(1).truncationMode(.middle).help(project.name)
                        Spacer()
                        Text(project.status(short: true)).font(.system(size: 12)).monospacedDigit()
                            .foregroundStyle(Theme.quiet).layoutPriority(1)
                    }
                    .accessibilityElement(children: .combine)
                    if project.unfinished { ProgressLine(value: project.progress) }
                }
                .padding(.vertical, 8)
            }
            if waiting > 0 {
                Text("\(waiting) file\(waiting == 1 ? "" : "s") waiting to upload")
                    .font(.system(size: 12)).foregroundStyle(Theme.quiet).padding(.vertical, 4)
            }
            if let first = problems.first {
                Button(action: projects) {
                    HStack(spacing: 7) {
                        Icon(.warn, size: 15)
                        Text(first).lineLimit(1)
                        Spacer(minLength: 0)
                        if problems.count > 1 { Text("+\(problems.count - 1)") }
                    }
                    .font(.system(size: 12)).foregroundStyle(Theme.danger).contentShape(Rectangle())
                }
                .buttonStyle(.plain).help(first).padding(.vertical, 4)
                .accessibilityLabel("Problem: \(first). Open Projects")
            }
        }
        .padding(EdgeInsets(top: 14, leading: 16, bottom: 6, trailing: 16))
    }

    private var footer: some View {
        HStack(spacing: 0) {
            item(.grid, "Projects", 8, projects)
            Spacer()
            item(.gear, "Settings", 10, settings)
            item(.power, "", 8, app.quit).accessibilityLabel("Quit multflow").help("Quit multflow")
        }
        .foregroundStyle(Color(hex: 0xC9C9CE))
        .padding(.horizontal, 8).padding(.vertical, 6)
    }

    private func item(_ glyph: Glyph, _ title: String, _ padding: CGFloat, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 7) {
                Icon(glyph, size: 16)
                if !title.isEmpty { Text(title) }
            }
            .padding(.horizontal, padding).frame(height: 32).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

/// As tall as its content, up to a limit. A ScrollView alone takes all the height it is offered.
struct Capped: Layout {
    let height: CGFloat
    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let ideal = subviews[0].sizeThatFits(ProposedViewSize(width: proposal.width, height: nil))
        return CGSize(width: ideal.width, height: min(ideal.height, height))
    }
    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        subviews[0].place(at: bounds.origin, proposal: ProposedViewSize(bounds.size))
    }
}
