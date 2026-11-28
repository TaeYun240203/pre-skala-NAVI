import MapKit
import SkalaCore
import SwiftUI

@MainActor
struct LocationPanel: View {
    let api: HarnessAPI
    let permission: PermissionState
    let collapsed: Bool
    @State private var route: RouteSnapshot?

    var body: some View {
        VStack(spacing: collapsed ? 0 : Space.s) {
            LocationMap(route: route)
            .id(route?.at)
            .aspectRatio(Size.panelAspect, contentMode: .fit)
            .clipShape(RoundedRectangle(cornerRadius: Radius.m))
            .frame(height: collapsed ? 0 : nil)
            .clipped()
            .accessibilityLabel("내 위치")
            .accessibilityIdentifier("panel.screen")
            .accessibilityHidden(collapsed)
            PanelStatusLine(
                dot: permission == .granted ? .connected : .notConnected,
                text: status
            )
        }
        .task(id: collapsed) {
            guard !collapsed else { return }
            if let shot = ShotState.current {
                route = shot == .panelLocationRoute ? ShotFixture.route : nil
                return
            }
            while !Task.isCancelled {
                do {
                    let latest = try await api.latestRoute()
                    guard !Task.isCancelled else { return }
                    route = latest
                } catch {
                    // Keep the last route on transport and server errors.
                }
                do { try await Task.sleep(for: .seconds(15)) } catch { return }
            }
        }
    }

    private var status: String {
        guard let route, let option = route.recommendedOption else {
            return permission == .granted ? "현재 위치를 따라가요" : "위치 권한이 없어요"
        }
        var parts = [option.label]
        if let arrival = SkalaTime.parse(option.arriveAt) {
            let formatter = DateFormatter()
            formatter.locale = Locale(identifier: "en_US_POSIX")
            formatter.dateFormat = "HH:mm"
            parts.append("\(formatter.string(from: arrival)) 도착")
        }
        parts.append(String(route.destination.name.prefix { $0 != "(" }).trimmingCharacters(in: .whitespaces))
        return parts.joined(separator: " · ")
    }
}

@MainActor
private struct LocationMap: View {
    let route: RouteSnapshot?
    @State private var position: MapCameraPosition

    init(route: RouteSnapshot?) {
        self.route = route
        if let route, let option = route.recommendedOption {
            let coordinates = option.path.map {
                CLLocationCoordinate2D(latitude: $0.lat, longitude: $0.lng)
            } + [
                CLLocationCoordinate2D(latitude: route.origin.lat, longitude: route.origin.lng),
                CLLocationCoordinate2D(latitude: route.destination.lat, longitude: route.destination.lng),
            ]
            let rect = coordinates.reduce(MKMapRect.null) { bounds, coordinate in
                bounds.union(MKMapRect(origin: MKMapPoint(coordinate), size: MKMapSize(width: 0, height: 0)))
            }
            _position = State(initialValue: .rect(rect.insetBy(
                dx: -rect.size.width * Size.routeCameraPaddingRatio,
                dy: -rect.size.height * Size.routeCameraPaddingRatio
            )))
        } else {
            _position = State(initialValue: .userLocation(fallback: .automatic))
        }
    }

    var body: some View {
        Map(position: $position) {
            UserAnnotation()
            if let route, let option = route.recommendedOption {
                if option.path.count > 1 {
                    MapPolyline(coordinates: option.path.map {
                        CLLocationCoordinate2D(latitude: $0.lat, longitude: $0.lng)
                    })
                    .stroke(Color("AccentColor"), lineWidth: Size.routeLineWidth)
                }
                Marker(route.destination.name, coordinate: CLLocationCoordinate2D(
                    latitude: route.destination.lat, longitude: route.destination.lng
                ))
                .tint(Color("AccentColor"))
            }
        }
        .mapControls {
            MapUserLocationButton()
            MapCompass()
        }
    }
}
