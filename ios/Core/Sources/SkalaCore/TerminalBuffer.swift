public struct TerminalBuffer: Equatable {
    public static let maxLines = 2_000
    public static let maxOSCLength = 4_096
    public static let tabWidth = 8

    private enum Escape: Equatable {
        case normal, esc, csi, osc(Int), oscEsc
    }

    private var rows: [[UnicodeScalar]] = [[]]
    private var column = 0
    private var escape = Escape.normal

    public init() {}

    public var lines: [String] { rows.map { String(String.UnicodeScalarView($0)) } }
    public var text: String { lines.joined(separator: "\n") }

    public mutating func reset() {
        self = TerminalBuffer()
    }

    public mutating func append(_ data: String) {
        for scalar in data.unicodeScalars {
            switch escape {
            case .normal: consume(scalar)
            case .esc: afterEscape(scalar)
            case .csi:
                switch scalar.value {
                case 0x20...0x3F: break
                case 0x40...0x7E: escape = .normal
                default:
                    escape = .normal
                    consume(scalar)
                }
            case let .osc(discarded):
                switch scalar.value {
                case 0x07: escape = .normal
                case 0x1B: escape = .oscEsc
                default:
                    escape = discarded + 1 == Self.maxOSCLength ? .normal : .osc(discarded + 1)
                }
            case .oscEsc:
                if scalar == "\\" {
                    escape = .normal
                } else {
                    afterEscape(scalar)
                }
            }
        }
    }

    private mutating func afterEscape(_ scalar: UnicodeScalar) {
        switch scalar.value {
        case 0x5B: escape = .csi
        case 0x5D: escape = .osc(0)
        case 0x20...0x2F: escape = .esc
        default: escape = .normal
        }
    }

    private mutating func consume(_ scalar: UnicodeScalar) {
        switch scalar.value {
        case 0x0A:
            rows.append([])
            if rows.count > Self.maxLines { rows.removeFirst() }
            column = 0
        case 0x0D:
            column = 0
        case 0x08:
            if column > 0 {
                column -= 1
                rows[rows.count - 1].remove(at: column)
            }
        case 0x09:
            for _ in 0..<(Self.tabWidth - column % Self.tabWidth) { write(" ") }
        case 0x1B:
            escape = .esc
        case 0x00...0x1F, 0x7F...0x9F:
            break
        default:
            write(scalar)
        }
    }

    private mutating func write(_ scalar: UnicodeScalar) {
        let line = rows.count - 1
        if column == rows[line].count {
            rows[line].append(scalar)
        } else {
            rows[line][column] = scalar
        }
        column += 1
    }
}
