import Charts
import SkalaCore
import SwiftUI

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
                if let stock, !stock.points.isEmpty {
                    StockChart(stock: stock)
                } else {
                    VStack(spacing: Space.s) {
                        Image(systemName: ChatPanel.stock.symbol).font(.largeTitle)
                        Text(placeholder).font(.footnote)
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
            .accessibilityElement(children: .combine)
            .accessibilityLabel(accessibilityText)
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

    private var placeholder: String {
        if let stock { return "\(stock.name) 차트를 불러오지 못했어요" }
        return loaded ? "대화에서 들은 종목이 아직 없어요" : "불러오는 중"
    }

    private var accessibilityText: String {
        guard let stock, let last = stock.last else { return "주식 차트. \(placeholder)" }
        var text = "\(stock.name) \(StockChart.won(last.close))원"
        if let rate = stock.changeRate { text += ", 전일 대비 \(StockChart.percent(rate))" }
        return text
    }
}

@MainActor
private struct StockChart: View {
    let stock: StockSnapshot

    private struct Day: Identifiable {
        let id: Date
        let close: Double
    }

    private var days: [Day] {
        stock.points.compactMap { point in
            Self.dayFormatter.date(from: point.date).map { Day(id: $0, close: point.close) }
        }
    }

    private var tint: Color {
        guard let rate = stock.changeRate else { return .secondary }
        return rate > 0 ? .red : (rate < 0 ? .blue : .secondary)
    }

    var body: some View {
        let days = days
        let closes = days.map(\.close)
        let low = closes.min() ?? 0
        let high = closes.max() ?? 0
        let pad = max((high - low) * 0.08, high * 0.002)
        VStack(alignment: .leading, spacing: Space.xs) {
            HStack(alignment: .firstTextBaseline, spacing: Space.s) {
                Text(stock.name).font(.subheadline.weight(.semibold))
                Spacer(minLength: 0)
                if let last = stock.last {
                    Text("\(Self.won(last.close))원").font(.subheadline.weight(.semibold)).monospacedDigit()
                }
                if let rate = stock.changeRate {
                    Text(Self.percent(rate)).font(.caption.weight(.semibold)).monospacedDigit().foregroundStyle(tint)
                }
            }
            Chart(days) { day in
                AreaMark(x: .value("날짜", day.id), yStart: .value("하단", low - pad), yEnd: .value("종가", day.close))
                    .foregroundStyle(LinearGradient(colors: [tint.opacity(0.25), tint.opacity(0.02)],
                                                    startPoint: .top, endPoint: .bottom))
                LineMark(x: .value("날짜", day.id), y: .value("종가", day.close))
                    .foregroundStyle(tint)
                    .lineStyle(StrokeStyle(lineWidth: 2))
            }
            .chartYScale(domain: (low - pad)...(high + pad))
            .chartXAxis {
                AxisMarks(values: .automatic(desiredCount: 3)) { _ in
                    AxisGridLine()
                    AxisValueLabel(format: .dateTime.month(.defaultDigits).day())
                }
            }
            .chartYAxis {
                AxisMarks(position: .trailing, values: .automatic(desiredCount: 3)) { value in
                    AxisGridLine()
                    AxisValueLabel { if let price = value.as(Double.self) { Text(Self.won(price)) } }
                }
            }
        }
        .padding(Space.s)
    }

    private static let dayFormatter: DateFormatter = {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone(identifier: "Asia/Seoul")
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter
    }()

    static func won(_ value: Double) -> String {
        value.formatted(.number.precision(.fractionLength(0)))
    }

    static func percent(_ rate: Double) -> String {
        (rate > 0 ? "+" : "") + rate.formatted(.number.precision(.fractionLength(2))) + "%"
    }
}
