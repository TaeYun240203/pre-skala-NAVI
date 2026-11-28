import SwiftUI

struct SettingsView: View {
    var preview = false
    @AppStorage("settings.proactiveLevel") private var level = "normal"
    @AppStorage("settings.quietStart") private var quietStart = "23:00"
    @AppStorage("settings.quietEnd") private var quietEnd = "07:00"
    @State private var previewLevel = "normal"
    @State private var previewQuietStart = "23:00"
    @State private var previewQuietEnd = "07:00"

    private let levels = ["low", "normal", "high"]
    private let titles = ["가끔", "보통", "자주"]

    private var levelValue: Binding<String> { preview ? $previewLevel : $level }
    private var levelIndex: Int { levels.firstIndex(of: levelValue.wrappedValue) ?? 1 }

    var body: some View {
        Form {
            Section {
                VStack(alignment: .leading, spacing: Space.s) {
                    Text(titles[levelIndex]).font(.headline)
                    Slider(value: Binding(get: { Double(levelIndex) }, set: { levelValue.wrappedValue = levels[Int($0)] }),
                           in: 0...2, step: 1) {
                        Text("먼저 말 거는 정도")
                    }
                    .labelsHidden()
                    .accessibilityValue(titles[levelIndex])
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
                    DatePicker("시작", selection: time(preview ? $previewQuietStart : $quietStart), displayedComponents: .hourAndMinute)
                        .labelsHidden()
                        .accessibilityIdentifier("proactive.quietStart")
                    Text("~").foregroundStyle(.secondary).accessibilityHidden(true)
                    DatePicker("끝", selection: time(preview ? $previewQuietEnd : $quietEnd), displayedComponents: .hourAndMinute)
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
        .formStyle(.grouped)
    }

    private func time(_ settingsValue: Binding<String>) -> Binding<Date> {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "HH:mm"
        return Binding(get: { formatter.date(from: settingsValue.wrappedValue) ?? Date() },
                       set: { settingsValue.wrappedValue = formatter.string(from: $0) })
    }
}
