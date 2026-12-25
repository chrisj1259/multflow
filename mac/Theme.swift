import AppKit
import SwiftUI

// MARK: - Colors: white is what you press, blue is what is moving, red is errors and clearing files.

extension Color {
    init(hex: UInt32) {
        self.init(.sRGB, red: Double(hex >> 16 & 255) / 255, green: Double(hex >> 8 & 255) / 255, blue: Double(hex & 255) / 255)
    }
}

enum Theme {
    static let ground = Color(hex: 0x0B0B0C), surface = Color(hex: 0x151517), raised = Color(hex: 0x1F1F22)
    static let line = Color(hex: 0x29292D), text = Color(hex: 0xF4F4F5), quiet = Color(hex: 0x9A9AA2)
    static let accent = Color(hex: 0x4D9FFF), danger = Color(hex: 0xFF8178), dangerFill = Color(hex: 0x2A1716)
}

// MARK: - Icons: one stroke set on a 24-point grid

enum Glyph: String, CaseIterable {
    case mirrorless = #"<path d="M4.500 7h15A1.500 1.500 0 0 1 21 8.500v9a1.500 1.500 0 0 1-1.500 1.500h-15A1.500 1.500 0 0 1 3 17.500v-9A1.500 1.500 0 0 1 4.500 7z"/><path d="M8.500 7V5.200h4V7M17.300 7v12M18.300 5h1.700"/><circle cx="10.200" cy="13" r="3.900"/><circle cx="10.200" cy="13" r="1.500"/>"#
    case action = #"<rect x="3" y="6.500" width="18" height="12.500" rx="2.600"/><path d="M6 4.500h3.500"/><rect x="12.600" y="8.700" width="6.200" height="6.200" rx="1.600"/><circle cx="15.700" cy="11.800" r="1.500"/><rect x="5.400" y="9" width="4.800" height="5.600" rx="0.900"/>"#
    case cinema = #"<rect x="3" y="9.500" width="12.500" height="9.500" rx="1.500"/><path d="M15.500 13l5.500-2.200v7L15.500 15.600M5 9.500V6h8.500v3.500M6 12.800h3.500"/>"#
    case drone = #"<path d="M3 7h6.500M14.500 7H21M6.200 7v1.800L9.500 11M17.800 7v1.800L14.500 11M9.800 14.500L8 18M14.200 14.500L16 18"/><rect x="9.300" y="10" width="5.400" height="4.500" rx="1.600"/><circle cx="12" cy="17" r="1.100"/>"#
    case card = #"<path d="M7.500 3.500H14l4 4V19a1.500 1.500 0 0 1-1.500 1.500h-9A1.500 1.500 0 0 1 6 19V5a1.500 1.500 0 0 1 1.500-1.500zM9.500 6.500V9M12 6.500V9"/>"#
    case drive = #"<rect x="4" y="5" width="16" height="14" rx="2"/><path d="M4 14.500h16M16.500 16.800h.6"/>"#
    case eject = #"<path d="M12 5.500l6.500 7.500h-13zM5.500 17.500h13"/>"#
    case folder = #"<path d="M3.500 6.500h6l2 2.300h9v9.700h-17z"/>"#
    case gear = #"<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>"#
    case grid = #"<rect x="4" y="5" width="16" height="4" rx="1"/><rect x="4" y="11" width="16" height="4" rx="1"/><path d="M4 19h16"/>"#
    case power = #"<path d="M12 4v7M7.500 6.800a7 7 0 1 0 9 0"/>"#
    case check = #"<path d="M5.500 12.500l4.200 4.200 8.800-9.200"/>"#
    case chev = #"<path d="M9.500 6l6 6-6 6"/>"#
    case down = #"<path d="M7 10l5 5 5-5"/>"#
    case plus = #"<path d="M12 5.500v13M5.500 12h13"/>"#
    case x = #"<path d="M7 7l10 10M17 7L7 17"/>"#
    case search = #"<circle cx="11" cy="11" r="5.500"/><path d="M15.200 15.200L19.500 19.500"/>"#
    case up = #"<path d="M12 19V6M6.500 11.500L12 6l5.500 5.500"/>"#
    case warn = #"<path d="M12 4.500l8.500 14.500h-17zM12 10v4M12 16.400v.2"/>"#
    case laptop = #"<path d="M5 5.500h14v10H5zM2.500 19h19"/>"#
    case pc = #"<rect x="6" y="3.500" width="12" height="17" rx="1.500"/><path d="M9 7h6M9 10h6M12 16.500v.2"/>"#
    case film = #"<path d="M3.500 5.500h17v13h-17zM8 5.500v13M16 5.500v13M3.500 12h17"/>"#
    case link = #"<path d="M10 14l4-4M8.5 11l-2.5 2.5a3.5 3.5 0 0 0 5 5L13.5 16M15.5 13l2.5-2.5a3.5 3.5 0 0 0-5-5L10.5 8"/>"#
    case note = #"<path d="M9 17.500V5.500l10-2v12"/><circle cx="6.500" cy="17.500" r="2.500"/><circle cx="16.500" cy="15.500" r="2.500"/>"#

    /// The kinds a camera or drive can have in config.json.
    static let devices: [(id: String, label: String, glyph: Glyph)] = [
        ("mirrorless", "Mirrorless camera", .mirrorless), ("action", "Action camera", .action),
        ("cinema", "Cinema camera", .cinema), ("drone", "Drone", .drone), ("card", "Card", .card), ("drive", "Drive", .drive),
    ]
    static func device(_ id: String?) -> Glyph { devices.first { $0.id == id }?.glyph ?? .card }

    @MainActor private static var cache: [Glyph: NSImage] = [:]
    @MainActor var image: NSImage {
        if let image = Self.cache[self] { return image }
        let svg = #"<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="black" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">"# + rawValue + "</svg>"
        let image = NSImage(data: Data(svg.utf8)) ?? NSImage()
        image.isTemplate = true
        Self.cache[self] = image
        return image
    }
}

/// Decorative: give the control around it an accessibility label.
struct Icon: View {
    let glyph: Glyph
    var size: CGFloat = 20
    init(_ glyph: Glyph, size: CGFloat = 20) { self.glyph = glyph; self.size = size }
    var body: some View {
        Image(nsImage: glyph.image).resizable().frame(width: size, height: size).accessibilityHidden(true)
    }
}

struct DeviceTile: View {
    let glyph: Glyph
    var size: CGFloat = 40
    var color = Theme.text
    var body: some View {
        Icon(glyph, size: size * 0.6).foregroundStyle(color)
            .frame(width: size, height: size)
            .background(Theme.raised, in: RoundedRectangle(cornerRadius: size / 4))
    }
}

struct Mark: View {
    var height: CGFloat = 14
    var body: some View {
        Canvas { context, size in
            let scale = size.height / 234
            func triangle(_ left: CGFloat) -> Path {
                Path { path in
                    path.move(to: CGPoint(x: left * scale, y: 38 * scale))
                    path.addLine(to: CGPoint(x: left * scale, y: 196 * scale))
                    path.addLine(to: CGPoint(x: (left + 128) * scale, y: 117 * scale))
                    path.closeSubpath()
                }
            }
            func draw(_ path: Path, _ color: Color, _ edge: CGFloat) {
                context.fill(path, with: .color(color))
                context.stroke(path, with: .color(color), style: StrokeStyle(lineWidth: edge * scale, lineJoin: .round))
            }
            draw(triangle(22), Theme.text, 40)
            draw(triangle(118), Theme.ground, 76)
            draw(triangle(118), Theme.accent, 40)
        }
        .frame(width: height * 268 / 234, height: height)
        .accessibilityHidden(true)
    }
}

// MARK: - Controls

struct FlowButton: ButtonStyle {
    enum Kind { case primary, secondary, danger }
    var kind = Kind.secondary
    var wide = false
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 13, weight: .semibold)).lineLimit(1)
            .padding(.horizontal, 14)
            .frame(maxWidth: wide ? .infinity : nil, minHeight: 32)
            .foregroundStyle(kind == .primary ? Theme.ground : kind == .danger ? Theme.danger : Theme.text)
            .background(kind == .primary ? Theme.text : kind == .danger ? Theme.dangerFill : Theme.raised,
                        in: RoundedRectangle(cornerRadius: 8))
            .contentShape(Rectangle())
            .opacity(!enabled ? 0.4 : configuration.isPressed ? 0.75 : 1)
    }
}

/// A square button holding only an icon. The label is spoken and shown as the tooltip.
struct IconButton: View {
    let glyph: Glyph
    let label: String
    var filled = false
    let action: () -> Void
    var body: some View {
        Button(action: action) {
            Icon(glyph, size: 17).foregroundStyle(filled ? Theme.text : Theme.quiet)
                .frame(width: 32, height: 32)
                .background(filled ? Theme.raised : .clear, in: RoundedRectangle(cornerRadius: 8))
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain).accessibilityLabel(label).help(label)
    }
}

struct FlowToggle: ToggleStyle {
    func makeBody(configuration: Configuration) -> some View {
        Button { configuration.isOn.toggle() } label: {
            HStack {
                configuration.label
                Capsule().fill(configuration.isOn ? Theme.text : Color(hex: 0x33333A)).frame(width: 36, height: 22)
                    .overlay(alignment: configuration.isOn ? .trailing : .leading) {
                        Circle().fill(configuration.isOn ? Theme.ground : Theme.quiet).padding(2)
                    }
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityRepresentation { Toggle(isOn: configuration.$isOn) { configuration.label } }
    }
}

struct ProgressLine: View {
    let value: Double  // 0 to 1
    var body: some View {
        GeometryReader { area in
            Capsule().fill(Theme.line).overlay(alignment: .leading) {
                Capsule().fill(value >= 1 ? Theme.text : Theme.accent).frame(width: area.size.width * min(max(value, 0), 1))
            }
        }
        .frame(height: 3)
        .accessibilityElement().accessibilityLabel("Progress").accessibilityValue("\(Int(value * 100)) percent")
    }
}

extension View {
    func field() -> some View {
        textFieldStyle(.plain).padding(.horizontal, 10).frame(minHeight: 32)
            .background(Theme.raised, in: RoundedRectangle(cornerRadius: 8))
    }
    func surface() -> some View { background(Theme.surface, in: RoundedRectangle(cornerRadius: 12)) }
    /// Every window and the panel: always black, whatever the Mac's appearance is.
    func themed() -> some View {
        font(.system(size: 13)).foregroundStyle(Theme.text).tint(Theme.accent)
            .background(Theme.ground).environment(\.colorScheme, .dark)
    }
}
