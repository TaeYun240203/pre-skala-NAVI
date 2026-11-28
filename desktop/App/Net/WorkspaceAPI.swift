import DeskCore
import Foundation
import SkalaCore

@MainActor
struct WorkspaceAPI {
    let client: HTTPClient
    let config: AppConfig

    func ticket(for tab: PanelTab) async -> TicketOutcome {
        await ticket(purpose: tab.rawValue).outcome
    }

    func ticket(purpose: String) async -> (outcome: TicketOutcome, interactive: Bool) {
        guard let endpoint = config.workspaceTicketsURL else { return (.retry, false) }
        do {
            let body = try SkalaJSON.encoder().encode(TicketRequest(for: purpose))
            let response = try await client.send("POST", endpoint, body: body, headers: .module)
            return (TicketOutcome.from(status: response.status, body: response.body), purpose == "terminal_input")
        } catch HTTPError.status(422, _) where purpose == "terminal_input" {
            return await ticket(purpose: "terminal")
        } catch HTTPError.status(let status, let detail) {
            return (TicketOutcome.from(status: status, detail: detail), false)
        } catch {
            return (.retry, false)
        }
    }

    func status() async -> ComputerStatus? {
        guard let endpoint = config.workspaceSeatURL?.deletingLastPathComponent().appending(path: "status"),
              let response = try? await client.send("GET", endpoint, headers: .module) else { return nil }
        return try? client.decode(ComputerStatus.self, from: response)
    }

    func requestSeat() async -> SeatOutcome {
        guard let endpoint = config.workspaceSeatURL else { return .unavailable }
        do {
            let response = try await client.send("POST", endpoint, headers: .module)
            return SeatOutcome.from(status: response.status, body: response.body)
        } catch HTTPError.status(let status, let detail) {
            return SeatOutcome.from(status: status, detail: detail)
        } catch {
            return .failed(0)
        }
    }
}
