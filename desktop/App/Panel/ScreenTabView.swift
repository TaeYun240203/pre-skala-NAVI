import DeskCore
import SwiftUI

struct ScreenTabView: View {
    let model: ScreenModel

    var body: some View {
        WorkspacePanel(display: model.display, tab: .screen, retry: model.retryNow, canInput: true) {
            if let display = model.renderDisplay {
                if display == .connected {
                    VStack(spacing: Space.s) {
                        Image(systemName: Symbols.remoteScreen).font(.largeTitle)
                        Text("원격 화면").font(.footnote)
                    }
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else {
                    Color.clear
                }
            } else {
                ScreenWebView(pageURL: model.pageURL, attempt: model.attempt, model: model)
                    .id(model.webViewID)
            }
        }
    }
}

struct WorkspacePanel<Content: View>: View {
    let display: PanelDisplay
    let tab: PanelTab
    let retry: () -> Void
    var canInput = false
    @ViewBuilder let content: () -> Content

    var body: some View {
        if display != .hidden {
            VStack(spacing: Space.s) {
                Group {
                    if display == .notConfigured {
                        ContentUnavailableView("워크스페이스가 설정되지 않았어요",
                                               systemImage: tab == .screen ? Symbols.display : Symbols.terminal,
                                               description: Text("연결할 주소가 정해지지 않았어요"))
                    } else {
                        content().overlay { overlay }
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .aspectRatio(Size.panelAspect, contentMode: .fit)
                .background(.fill.tertiary, in: RoundedRectangle(cornerRadius: Radius.m))
                .clipShape(RoundedRectangle(cornerRadius: Radius.m))
                .accessibilityIdentifier("panel.screen")
                PanelStatusLine(display: display, canInput: canInput)
            }
        }
    }

    @ViewBuilder
    private var overlay: some View {
        switch display {
        case .connecting:
            ProgressView().accessibilityLabel("붙는 중")
        case .starting:
            ProgressView("준비 중").accessibilityLabel("준비 중")
        case .waiting:
            unavailable(title: tab == .screen ? "화면에 붙지 못했어요" : "터미널에 붙지 못했어요",
                        symbol: Symbols.panelWaiting, message: "잠시 뒤에 스스로 다시 붙어요", button: "지금 다시 시도")
        case .stopped(let reason):
            let message = switch reason {
            case .unauthorized: "로그인을 확인하지 못했어요. 다시 로그인한 뒤 시도해 주세요"
            case .full: "워크스페이스 자리가 모두 찼어요"
            default: "이 계정의 워크스페이스가 없거나 꺼져 있어요"
            }
            unavailable(title: tab == .screen ? "화면을 열 수 없어요" : "터미널을 열 수 없어요",
                        symbol: Symbols.panelStopped, message: message, button: "다시 시도")
        default: EmptyView()
        }
    }

    private func unavailable(title: String, symbol: String, message: String, button: String) -> some View {
        ContentUnavailableView {
            Label(title, systemImage: symbol)
        } description: {
            Text(message)
        } actions: {
            Button(button, action: retry)
                .buttonStyle(.bordered)
                .accessibilityIdentifier("panel.retry")
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color(nsColor: .windowBackgroundColor))
    }
}

private struct PanelStatusLine: View {
    let display: PanelDisplay
    let canInput: Bool

    private var title: String {
        switch display {
        case .hidden: ""
        case .notConfigured: "설정 없음"
        case .connecting: "붙는 중"
        case .starting: "준비 중"
        case .connected: canInput ? "연결됨 · 입력 가능" : "연결됨 · 보기 전용"
        case .waiting: "끊김 · 다시 붙는 중"
        case .stopped: "멈춤"
        }
    }

    private var state: ConnectionDot.State {
        switch display {
        case .connecting, .starting: .connecting
        case .connected: .connected
        default: .inactive
        }
    }

    var body: some View {
        HStack(spacing: Space.xs) {
            ConnectionDot(state: state)
            Text(title).font(.footnote).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity)
        .accessibilityElement(children: .combine)
    }
}
