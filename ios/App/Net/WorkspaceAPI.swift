import Foundation
import SkalaCore

@MainActor
struct WorkspaceAPI {
    let http: HTTPClient
    let base: URL

    var socketBase: URL? { http.workspaceSocketBase }

    func ticket(for target: String) async -> (outcome: TicketOutcome, interactive: Bool) {
        do {
            let body = try SkalaJSON.encoder().encode(TicketRequest(for: target))
            let response = try await http.send("POST", to: base.appending(path: "tickets"),
                                               body: body, headers: .module)
            return (TicketOutcome.from(status: response.status, body: response.data), target == "terminal_input")
        } catch HTTPError.status(422, _) where target == "terminal_input" {
            return await ticket(for: "terminal")
        } catch let HTTPError.status(status, detail) {
            return (TicketOutcome.from(status: status, detail: detail), false)
        } catch {
            return (.retry, false)
        }
    }

    func status() async -> ComputerStatus? {
        guard let response = try? await http.send("GET", to: base.appending(path: "status"), headers: .module) else { return nil }
        return try? http.decode(ComputerStatus.self, from: response)
    }

    func requestSeat() async -> SeatOutcome {
        do {
            let response = try await http.send("POST", to: base.appending(path: "seat"), headers: .module)
            return SeatOutcome.from(status: response.status, body: response.data)
        } catch let HTTPError.status(status, detail) {
            return SeatOutcome.from(status: status, detail: detail)
        } catch {
            return .failed(0)
        }
    }
}
