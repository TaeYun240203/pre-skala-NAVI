import Foundation
import SkalaCore

@MainActor
struct WorkspaceAPI {
    let http: HTTPClient
    let base: URL

    var socketBase: URL? { http.workspaceSocketBase }

    func ticket(for target: String) async -> TicketOutcome {
        do {
            let body = try SkalaJSON.encoder().encode(TicketRequest(for: target))
            let response = try await http.send("POST", to: base.appending(path: "tickets"),
                                               body: body, headers: .module)
            return TicketOutcome.from(status: response.status, body: response.data)
        } catch let HTTPError.status(status, _) {
            return TicketOutcome.from(status: status, body: Data())
        } catch {
            return .retry
        }
    }
}
