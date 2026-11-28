import SwiftUI

enum Space {
    static let xs: CGFloat = 4
    static let s: CGFloat = 8
    static let m: CGFloat = 12
    static let l: CGFloat = 16
    static let xl: CGFloat = 24
    static let xxl: CGFloat = 48
}

enum Radius {
    static let s: CGFloat = 8
    static let m: CGFloat = 16
    static let l: CGFloat = 24
}

enum Size {
    static let hit: CGFloat = 44
    static let panelAspect: CGFloat = 1.6
    static let barUnit: CGFloat = 3
    static let barCount = 12
    static let barMaxLevel = 8
    static let drawerWidthRatio: CGFloat = 0.8
    static let drawerMaxWidth: CGFloat = 360
    static let scrimOpacity = 0.2
    static let macWindow = CGSize(width: 1100, height: 700)
    static let macSidebarWidth: CGFloat = 220
    static let macPanelWidth: CGFloat = 400
    static let macSheet = CGSize(width: 460, height: 560)
    static let macColumn: CGFloat = 360
}

enum Palette {
    static let accent = Color("AccentColor")
    static let accentSoft = Color("AccentSoft")
}

struct ConnectionDot: View {
    enum State {
        case connected, connecting, inactive
    }

    let state: State

    private var color: Color {
        switch state {
        case .connected: .green
        case .connecting: .orange
        case .inactive: .secondary
        }
    }

    var body: some View {
        Image(systemName: state == .inactive ? Symbols.dotOff : Symbols.dotOn)
            .font(.caption2)
            .foregroundStyle(color)
            .accessibilityHidden(true)
    }
}

struct ErrorLine: View {
    let text: String
    var retry: (() -> Void)? = nil
    var discard: (() -> Void)? = nil
    var retryDisabled = false

    var body: some View {
        Group {
            if retry == nil && discard == nil {
                label
            } else {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: Space.s) {
                        label
                        Spacer(minLength: Space.s)
                        actions
                    }
                    VStack(alignment: .leading, spacing: Space.xs) {
                        label
                        HStack(spacing: Space.l) { actions }
                    }
                }
            }
        }
        .font(.footnote)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var label: some View {
        Label {
            Text(text).foregroundStyle(.secondary)
        } icon: {
            Image(systemName: Symbols.error).foregroundStyle(.red)
        }
    }

    @ViewBuilder
    private var actions: some View {
        if let retry {
            Button(action: retry) { Text("다시 보내기").fontWeight(.semibold) }
                .buttonStyle(.borderless)
                .disabled(retryDisabled)
                .accessibilityIdentifier("chat.retry")
        }
        if let discard {
            Button("지우기", role: .destructive, action: discard)
                .buttonStyle(.borderless)
                .accessibilityIdentifier("chat.discard")
        }
    }
}

enum PageLoad<Value> {
    case loading, loaded(Value), failed(String)
}

struct LoadingRow: View {
    var body: some View {
        ProgressView()
            .frame(maxWidth: .infinity)
            .accessibilityLabel("불러오는 중")
    }
}

struct LoadFailedRow: View {
    var text = "불러오지 못했어요"
    let retry: () -> Void

    var body: some View {
        HStack(spacing: Space.s) {
            ErrorLine(text: text)
            Button(action: retry) { Text("다시 시도").fontWeight(.semibold) }
                .buttonStyle(.borderless)
                .accessibilityIdentifier("page.retry")
        }
        .font(.footnote)
    }
}

struct PageErrorRow: View {
    let text: String

    var body: some View {
        ErrorLine(text: text).accessibilityIdentifier("page.error")
    }
}
