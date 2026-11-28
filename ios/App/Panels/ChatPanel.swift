import SwiftUI
import SkalaCore

@MainActor
enum ChatPanel: Hashable {
    case terminal, monitor, location

    init?(wire: String) {
        switch wire {
        case "terminal": self = .terminal
        case "monitor": self = .monitor
        case "location": self = .location
        default: return nil
        }
    }

    var symbol: String {
        switch self {
        case .terminal: return "terminal"
        case .monitor: return "display"
        case .location: return "location.circle"
        }
    }

    var title: String {
        switch self {
        case .terminal: return "터미널"
        case .monitor: return "워크스페이스 화면"
        case .location: return "내 위치"
        }
    }
}

@MainActor
enum PanelState {
    case notConfigured, connecting, starting, connected, waiting, stopped

    var status: String {
        switch self {
        case .notConfigured: return "설정 없음"
        case .connecting: return "붙는 중"
        case .starting: return "준비 중"
        case .connected: return "연결됨 · 보기 전용"
        case .waiting: return "끊김 · 다시 붙는 중"
        case .stopped: return "멈춤"
        }
    }

    var dot: DotState {
        switch self {
        case .connected: return .connected
        case .connecting, .starting: return .connecting
        default: return .notConnected
        }
    }
}

@MainActor
struct PanelCard<Content: View>: View {
    @ViewBuilder let content: Content

    var body: some View {
        content
            .padding(Space.s)
            .glassEffect(.regular, in: RoundedRectangle(cornerRadius: Radius.l))
            .padding(.horizontal, Space.l)
            .padding(.bottom, Space.s)
            .accessibilityElement(children: .contain)
            .accessibilityIdentifier("panel.card")
    }
}

@MainActor
struct PanelScreenBox<Content: View>: View {
    let panel: ChatPanel
    let state: PanelState
    let stopReason: TicketStopReason?
    let onRetryNow: () -> Void
    let onRetry: () -> Void
    @ViewBuilder let content: Content

    var body: some View {
        Group {
            if state == .notConfigured {
                ContentUnavailableView(
                    "워크스페이스가 설정되지 않았어요", systemImage: panel.symbol,
                    description: Text("연결할 주소가 정해지지 않았어요")
                )
            } else {
                content
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .overlay { cover }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .aspectRatio(Size.panelAspect, contentMode: .fit)
        .background(.fill.tertiary, in: RoundedRectangle(cornerRadius: Radius.m))
        .clipShape(RoundedRectangle(cornerRadius: Radius.m))
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("panel.screen")
    }

    @ViewBuilder private var cover: some View {
        switch state {
        case .connecting:
            ProgressView().accessibilityLabel("붙는 중")
        case .starting:
            ProgressView("준비 중").accessibilityLabel("준비 중")
        case .waiting:
            unavailable(
                panel == .monitor ? "화면에 붙지 못했어요" : "터미널에 붙지 못했어요",
                symbol: "wifi.slash", detail: "잠시 뒤에 스스로 다시 붙어요",
                button: "지금 다시 시도", action: onRetryNow
            )
        case .stopped:
            unavailable(
                panel == .monitor ? "화면을 열 수 없어요" : "터미널을 열 수 없어요",
                symbol: "exclamationmark.triangle",
                detail: stopDetail,
                button: "다시 시도", action: onRetry
            )
        case .notConfigured, .connected:
            EmptyView()
        }
    }

    private var stopDetail: String {
        switch stopReason {
        case .unauthorized: return "로그인을 확인하지 못했어요. 다시 로그인한 뒤 시도해 주세요"
        case .full: return "워크스페이스 자리가 모두 찼어요"
        case .notFound, nil: return "이 계정의 워크스페이스가 없거나 꺼져 있어요"
        }
    }

    private func unavailable(_ title: String, symbol: String, detail: String,
                             button: String, action: @escaping () -> Void) -> some View {
        ContentUnavailableView {
            Label(title, systemImage: symbol)
        } description: {
            Text(detail)
        } actions: {
            Button(button, action: action)
                .buttonStyle(.bordered)
                .accessibilityIdentifier("panel.retry")
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color(uiColor: .secondarySystemBackground))
    }
}

@MainActor
struct PanelStatusLine: View {
    let dot: DotState
    let text: String

    var body: some View {
        HStack(spacing: Space.xs) {
            ConnectionDot(state: dot)
            Text(text).font(.footnote).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity)
        .accessibilityElement(children: .combine)
    }
}

@MainActor
enum DotState {
    case connected, connecting, notConnected
}

@MainActor
struct ConnectionDot: View {
    let state: DotState

    private var color: AnyShapeStyle {
        switch state {
        case .connected: return AnyShapeStyle(Color.green)
        case .connecting: return AnyShapeStyle(Color.orange)
        case .notConnected: return AnyShapeStyle(.secondary)
        }
    }

    var body: some View {
        Image(systemName: state == .notConnected ? "circle" : "circle.fill")
            .font(.caption2)
            .foregroundStyle(color)
            .accessibilityHidden(true)
    }
}
