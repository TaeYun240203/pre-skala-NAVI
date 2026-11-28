import Foundation
import SkalaCore

@MainActor
struct HarnessAPI {
    let http: HTTPClient
    let base: URL

    private var endpoint: URL { base.appending(path: "harness/v1/schedules") }

    func latestRoute() async throws -> RouteSnapshot? {
        do {
            let response = try await http.send("GET", to: base.appending(path: "harness/v1/route"),
                                               headers: .backend)
            return try http.decode(RouteSnapshot.self, from: response)
        } catch HTTPError.status(404, _) {
            return nil
        }
    }

    func latestStock() async throws -> StockSnapshot? {
        do {
            let response = try await http.send("GET", to: base.appending(path: "harness/v1/stock"),
                                               headers: .backend)
            return try http.decode(StockSnapshot.self, from: response)
        } catch HTTPError.status(404, _) {
            return nil
        }
    }

    func schedules() async throws -> [Schedule] {
        let response = try await http.send("GET", to: endpoint, headers: .backend)
        return try http.decode(SchedulesResponse.self, from: response).schedules
    }

    func setEnabled(_ scheduleId: String, enabled: Bool) async throws -> Schedule {
        let body = try SkalaJSON.encoder().encode(SchedulePatch(enabled: enabled))
        let response = try await http.send("PATCH", to: endpoint.appending(component: scheduleId),
                                           body: body, headers: .backend)
        return try http.decode(Schedule.self, from: response)
    }

    func delete(_ scheduleId: String) async throws {
        _ = try await http.send("DELETE", to: endpoint.appending(component: scheduleId), headers: .backend)
    }
}
