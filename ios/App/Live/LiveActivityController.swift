import ActivityKit
import Foundation
import SkalaCore

@MainActor
final class LiveActivityController {
    private typealias Card = Activity<MrSkalaActivityAttributes>
    private static let staleAfter: TimeInterval = 30

    private let listening: ListeningController
    private let capture: AudioCapture
    private var activity: Card?
    private var activeScene = true
    private var started = false
    private var timer: Task<Void, Never>?

    init(listening: ListeningController, capture: AudioCapture) {
        self.listening = listening
        self.capture = capture
    }

    func endLeftovers() {
        let leftovers = Card.activities
        Task {
            for card in leftovers { await card.end(nil, dismissalPolicy: .immediate) }
        }
    }

    func start() {
        started = true
        listeningChanged()
    }

    func stop() {
        started = false
        let card = activity
        activity = nil
        timer?.cancel()
        timer = nil
        if let card { Task { await card.end(nil, dismissalPolicy: .immediate) } }
    }

    func listeningChanged() {
        guard started else { return }
        guard let card = currentActivity() else {
            startIfNeeded()
            return
        }
        let mode = currentMode
        let situation = LiveCardRules.situation(listening.stateSummary)
        guard card.content.state.mode != mode || card.content.state.situation != situation else { return }
        let content = makeContent()
        Task { await card.update(content) }
    }

    func sceneBecameActive() {
        activeScene = true
        if let card = currentActivity() {
            let content = makeContent()
            Task { await card.update(content) }
        } else {
            startIfNeeded()
        }
    }

    func sceneLeftActive() {
        activeScene = false
    }

    private var currentMode: LiveCardRules.Mode {
        .init(
            recording: listening.isRecording,
            locationEnabled: listening.locationWanted && listening.locationPermission == .granted
        )
    }

    private func currentActivity() -> Card? {
        guard let activity else { return nil }
        if activity.activityState == .ended || activity.activityState == .dismissed {
            self.activity = nil
            timer?.cancel()
            timer = nil
            return nil
        }
        return activity
    }

    private func startIfNeeded() {
        guard started, activeScene, currentActivity() == nil,
              ActivityAuthorizationInfo().areActivitiesEnabled else { return }
        do {
            activity = try Card.request(attributes: MrSkalaActivityAttributes(),
                                        content: makeContent(), pushType: nil)
            timer = Task { [weak self] in
                while !Task.isCancelled {
                    let interval: Duration = self?.listening.isRecording == true ? .seconds(2) : .seconds(10)
                    do { try await Task.sleep(for: interval) } catch { return }
                    guard let self, let card = self.currentActivity() else { return }
                    await card.update(self.makeContent())
                }
            }
        } catch {
            print("Live Activity request failed: \(error)")
        }
    }

    private func makeContent() -> ActivityContent<MrSkalaActivityAttributes.ContentState> {
        let mode = currentMode
        var bars: [Int] = []
        if mode == .microphone {
            bars = ShotState.current == .liveIsland
                ? ShotFixture.liveBars : LiveCardRules.bars(from: capture.takePeaks())
        }
        return ActivityContent(
            state: .init(mode: mode, situation: LiveCardRules.situation(listening.stateSummary), bars: bars),
            staleDate: Date.now.addingTimeInterval(Self.staleAfter)
        )
    }
}
