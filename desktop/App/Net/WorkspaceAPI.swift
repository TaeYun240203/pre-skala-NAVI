import DeskCore
import Foundation
import SkalaCore

@MainActor
struct WorkspaceAPI {
    let client: HTTPClient
    let config: AppConfig

    func ticket(for tab: PanelTab) async -> TicketOutcome {
        guard let endpoint = config.workspaceTicketsURL else { return .retry }
        do {
            let body = try SkalaJSON.encoder().encode(TicketRequest(for: tab.rawValue))
            let response = try await client.send("POST", endpoint, body: body, headers: .module)
            return TicketOutcome.from(status: response.status, body: response.body)
        } catch HTTPError.status(let status, _) {
            return TicketOutcome.from(status: status, body: Data())
        } catch {
            return .retry
        }
    }
}
