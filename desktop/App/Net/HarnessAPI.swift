import Foundation
import SkalaCore

@MainActor
struct HarnessAPI {
    let client: HTTPClient
    let config: AppConfig

    private var endpoint: URL { config.harnessBase.appending(path: "harness/v1/schedules") }

    func schedules() async throws -> [Schedule] {
        let response = try await client.send("GET", endpoint, headers: .backend)
        return try client.decode(SchedulesResponse.self, from: response).schedules
    }

    func setEnabled(_ scheduleId: String, enabled: Bool) async throws -> Schedule {
        let body = try SkalaJSON.encoder().encode(SchedulePatch(enabled: enabled))
        let response = try await client.send("PATCH", endpoint.appending(component: scheduleId), body: body, headers: .backend)
        return try client.decode(Schedule.self, from: response)
    }

    func delete(_ scheduleId: String) async throws {
        _ = try await client.send("DELETE", endpoint.appending(component: scheduleId), headers: .backend)
    }
}
