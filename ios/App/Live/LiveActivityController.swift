import ActivityKit
import Foundation
import SkalaCore

@MainActor
final class LiveActivityController {
    private typealias Card = Activity<MrSkalaActivityAttributes>
    private static let liveUpdateInterval: Duration = .seconds(2)

    private let listening: ListeningController
    private let capture: AudioCapture
    private var activity: Card?
    private var activeScene = true
    private var previousState = ListeningState.off
    private var situation = ""
    private var timer: Task<Void, Never>?

    init(listening: ListeningController, capture: AudioCapture) {
        self.listening = listening
        self.capture = capture
    }

    func endLeftovers() {
        let leftovers = Card.activities
        for card in leftovers { finish(card, situation: "") }
    }

    func listeningChanged() {
        let existing = currentActivity()
        let newSituation = LiveCardRules.situation(listening.stateSummary)
        let situationChanged = newSituation != situation
        situation = newSituation
        if listening.state != previousState {
            previousState = listening.state
            if listening.state == .listening {
                startIfNeeded()
            } else {
                end()
            }
        }
        if situationChanged, let existing, activity?.id == existing.id {
            let content = makeContent()
            Task { await existing.update(content) }
        }
    }

    func sceneBecameActive() {
        activeScene = true
        startIfNeeded()
    }

    func sceneLeftActive() {
        activeScene = false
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
        guard activeScene, listening.state == .listening, currentActivity() == nil,
              ActivityAuthorizationInfo().areActivitiesEnabled else { return }
        do {
            activity = try Card.request(attributes: MrSkalaActivityAttributes(),
                                        content: makeContent(), pushType: nil)
            timer = Task { [weak self] in
                while !Task.isCancelled {
                    do { try await Task.sleep(for: Self.liveUpdateInterval) } catch { return }
                    guard let self, self.listening.state == .listening,
                          let activity = self.currentActivity() else { return }
                    await activity.update(self.makeContent())
                }
            }
        } catch {
            print("Live Activity request failed: \(error)")
        }
    }

    private func makeContent() -> ActivityContent<MrSkalaActivityAttributes.ContentState> {
        let bars = ShotState.current == .liveIsland
            ? ShotFixture.liveBars : LiveCardRules.bars(from: capture.takePeaks())
        return ActivityContent(state: .init(situation: situation, bars: bars),
                               staleDate: nil, relevanceScore: 0)
    }

    private func end() {
        let current = currentActivity()
        activity = nil
        timer?.cancel()
        timer = nil
        if let current { finish(current, situation: situation) }
    }

    private func finish(_ activity: Card, situation: String) {
        let content = ActivityContent(
            state: MrSkalaActivityAttributes.ContentState(
                situation: situation, bars: Array(repeating: 0, count: LiveCardRules.barCount)
            ),
            staleDate: nil
        )
        Task { await activity.end(content, dismissalPolicy: .immediate) }
    }
}
