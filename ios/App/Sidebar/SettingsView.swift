import SwiftUI

@MainActor
private enum ProactiveLevel: String, CaseIterable {
    case low, normal, high

    var title: String {
        switch self {
        case .low: return "가끔"
        case .normal: return "보통"
        case .high: return "자주"
        }
    }
}

@MainActor
struct SettingsView: View {
    @AppStorage("settings.proactiveLevel") private var level = "normal"
    @AppStorage("launchMicOn") private var launchMic = true
    @AppStorage("launchLocationOn") private var launchLocation = true

    init(model: AppModel) {}

    var body: some View {
        Form {
            Section {
                NavigationLink(value: SidebarPage.proactive) {
                    LabeledContent("선톡", value: (ProactiveLevel(rawValue: level) ?? .normal).title)
                }
            }
            Section {
                Toggle("마이크 켜기", isOn: ShotState.current == nil ? $launchMic : .constant(launchMic))
                    .toggleStyle(.switch)
                    .tint(Color("AccentColor"))
                    .accessibilityIdentifier("settings.launchMic")
                Toggle("위치 켜기", isOn: ShotState.current == nil ? $launchLocation : .constant(launchLocation))
                    .toggleStyle(.switch)
                    .tint(Color("AccentColor"))
                    .accessibilityIdentifier("settings.launchLocation")
            } header: {
                Text("앱을 켤 때")
            } footer: {
                Text("앱이 꺼져 있다가 켜질 때 이 설정대로 시작해요. 켜져 있는 동안에는 직접 바꾸기 전까지 그대로예요.")
            }
        }
        .navigationTitle("설정")
        .navigationBarTitleDisplayMode(.inline)
    }
}

@MainActor
struct ProactiveView: View {
    @AppStorage("settings.proactiveLevel") private var storedLevel = "normal"
    @AppStorage("settings.quietStart") private var quietStart = "23:00"
    @AppStorage("settings.quietEnd") private var quietEnd = "07:00"

    init(model: AppModel) {}

    private var level: ProactiveLevel { ProactiveLevel(rawValue: storedLevel) ?? .normal }

    var body: some View {
        Form {
            Section {
                VStack(alignment: .leading, spacing: Space.s) {
                    Text(level.title).font(.headline)
                    Slider(value: slider, in: 0...2, step: 1) { Text("먼저 말 거는 정도") }
                        .labelsHidden()
                        .accessibilityValue(level.title)
                        .accessibilityIdentifier("proactive.level")
                    HStack {
                        Text("가끔")
                        Spacer(minLength: Space.s)
                        Text("자주")
                    }
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .accessibilityHidden(true)
                }
                .padding(.vertical, Space.xs)
            } header: {
                Text("먼저 말 거는 정도")
            } footer: {
                Text("자주에 가까울수록 mr.skala가 먼저 말을 거는 일이 많아져요.")
            }
            Section {
                HStack(spacing: Space.s) {
                    Spacer(minLength: 0)
                    DatePicker("시작", selection: time($quietStart, fallback: 23), displayedComponents: .hourAndMinute)
                        .labelsHidden()
                        .accessibilityIdentifier("proactive.quietStart")
                    Text("~").foregroundStyle(.secondary).accessibilityHidden(true)
                    DatePicker("끝", selection: time($quietEnd, fallback: 7), displayedComponents: .hourAndMinute)
                        .labelsHidden()
                        .accessibilityIdentifier("proactive.quietEnd")
                    Spacer(minLength: 0)
                }
            } header: {
                Text("방해하지 않을 시간")
            } footer: {
                Text("이 시간에는 먼저 말을 걸지 않아요.")
            }
        }
        .navigationTitle("선톡")
        .navigationBarTitleDisplayMode(.inline)
    }

    private var slider: Binding<Double> {
        Binding {
            Double(ProactiveLevel.allCases.firstIndex(of: level) ?? 1)
        } set: { value in
            guard ShotState.current == nil else { return }
            storedLevel = ProactiveLevel.allCases[Int(value)].rawValue
        }
    }

    private func time(_ storage: Binding<String>, fallback: Int) -> Binding<Date> {
        Binding {
            let parts = storage.wrappedValue.split(separator: ":").compactMap { Int($0) }
            let isTime = parts.count == 2 && (0...23).contains(parts[0]) && (0...59).contains(parts[1])
            return Calendar.current.date(bySettingHour: isTime ? parts[0] : fallback,
                                         minute: isTime ? parts[1] : 0, second: 0, of: .now) ?? .now
        } set: { date in
            guard ShotState.current == nil else { return }
            let parts = Calendar.current.dateComponents([.hour, .minute], from: date)
            storage.wrappedValue = String(format: "%02d:%02d", parts.hour ?? 0, parts.minute ?? 0)
        }
    }
}

@MainActor
enum PageLoad<Value> {
    case loading, failed, loaded(Value)

    var value: Value? {
        if case let .loaded(value) = self { return value }
        return nil
    }
}

@MainActor
struct LoadingRow: View {
    var body: some View {
        ProgressView()
            .frame(maxWidth: .infinity)
            .accessibilityLabel("불러오는 중")
    }
}

@MainActor
struct LoadFailedRow: View {
    var text = "불러오지 못했어요"
    let retry: () -> Void

    var body: some View {
        HStack(spacing: Space.s) {
            ErrorLine(text: text)
            Button("다시 시도", action: retry)
                .buttonStyle(.borderless)
                .fontWeight(.semibold)
                .accessibilityIdentifier("page.retry")
        }
        .font(.footnote)
    }
}

@MainActor
struct ChangeFailedRow: View {
    let text: String

    var body: some View {
        ErrorLine(text: text).accessibilityIdentifier("page.error")
    }
}
