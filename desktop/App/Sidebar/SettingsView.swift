import SwiftUI
import SkalaCore

struct SettingsView: View {
    var preview = false
    @AppStorage("settings.proactiveLevel") private var level: InterventionLevel = .normal
    @AppStorage("settings.quietStart") private var quietStart = "23:00"
    @AppStorage("settings.quietEnd") private var quietEnd = "07:00"
    @State private var previewLevel: InterventionLevel = .normal
    @State private var previewQuietStart = "23:00"
    @State private var previewQuietEnd = "07:00"

    private var levelValue: Binding<InterventionLevel> { preview ? $previewLevel : $level }
    private var selectedLevel: InterventionLevel { levelValue.wrappedValue }

    var body: some View {
        Form {
            Section {
                VStack(alignment: .leading, spacing: Space.s) {
                    Text(selectedLevel.displayValue).font(.headline)
                    Slider(value: slider, in: 1...5, step: 1) {
                        Text("Intervention Level")
                    }
                    .labelsHidden()
                    .accessibilityValue(selectedLevel.displayValue)
                    .accessibilityIdentifier("proactive.level")
                    HStack {
                        ForEach(InterventionLevel.allCases, id: \.self) { step in
                            Text(step.number, format: .number)
                            if step != .veryHigh { Spacer(minLength: 0) }
                        }
                    }
                    .font(.footnote.monospacedDigit())
                    .foregroundStyle(.secondary)
                    .accessibilityHidden(true)
                }
                .padding(.vertical, Space.xs)
            } header: {
                Text("Intervention Level")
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

    private var slider: Binding<Double> {
        Binding { Double(selectedLevel.number) } set: { value in
            levelValue.wrappedValue = InterventionLevel.allCases[Int(value) - 1]
        }
    }

    private func time(_ settingsValue: Binding<String>) -> Binding<Date> {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "HH:mm"
        return Binding(get: { formatter.date(from: settingsValue.wrappedValue) ?? Date() },
                       set: { settingsValue.wrappedValue = formatter.string(from: $0) })
    }
}
