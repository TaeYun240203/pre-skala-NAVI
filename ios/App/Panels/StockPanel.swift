import SkalaCore
import SwiftUI
import WebKit

@MainActor
struct StockPanel: View {
    let api: HarnessAPI
    let collapsed: Bool
    let refresh: Int?
    @State private var stock: StockSnapshot?
    @State private var loaded = false

    var body: some View {
        VStack(spacing: collapsed ? 0 : Space.s) {
            Group {
                if let stock, ShotState.current == nil, let url = URL(string: stock.chartUrl) {
                    StockChartView(url: url).id(stock.code)
                } else {
                    VStack(spacing: Space.s) {
                        Image(systemName: ChatPanel.stock.symbol).font(.largeTitle)
                        Text(stock?.name ?? (loaded ? "대화에서 들은 종목이 아직 없어요" : "불러오는 중"))
                            .font(.footnote)
                    }
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                }
            }
            .aspectRatio(Size.panelAspect, contentMode: .fit)
            .background(.fill.tertiary, in: RoundedRectangle(cornerRadius: Radius.m))
            .clipShape(RoundedRectangle(cornerRadius: Radius.m))
            .frame(height: collapsed ? 0 : nil)
            .clipped()
            .accessibilityLabel("주식 차트")
            .accessibilityIdentifier("panel.screen")
            .accessibilityHidden(collapsed)
            PanelStatusLine(dot: stock == nil ? .notConnected : .connected,
                            text: stock.map { "\($0.name) · \($0.code)" } ?? "종목 없음")
        }
        .task(id: "\(collapsed)-\(refresh ?? 0)") {
            guard !collapsed else { return }
            if let shot = ShotState.current {
                stock = shot == .panelStock ? ShotFixture.stock : nil
                loaded = true
                return
            }
            while !Task.isCancelled {
                do {
                    let latest = try await api.latestStock()
                    guard !Task.isCancelled else { return }
                    if latest != stock { stock = latest }
                } catch {
                    // Keep the last stock on transport and server errors.
                }
                loaded = true
                do { try await Task.sleep(for: .seconds(15)) } catch { return }
            }
        }
    }
}

@MainActor
private struct StockChartView: UIViewRepresentable {
    let url: URL

    func makeUIView(context: Context) -> WKWebView {
        let view = WKWebView(frame: .zero, configuration: WKWebViewConfiguration())
        view.scrollView.isScrollEnabled = false
        view.load(URLRequest(url: url))
        return view
    }

    func updateUIView(_ view: WKWebView, context: Context) {}
}
