import CoreLocation
import SkalaCore

@MainActor
final class LocationSource: NSObject, @preconcurrency CLLocationManagerDelegate {
    private let manager = CLLocationManager()
    private var wanted = false
    private var updating = false
    private(set) var latest: AOMLocation?
    var onUpdate: (() -> Void)?
    var onAuthorizationChange: (() -> Void)?

    override init() {
        super.init()
        manager.distanceFilter = 20
        manager.desiredAccuracy = kCLLocationAccuracyNearestTenMeters
        manager.allowsBackgroundLocationUpdates = true
        manager.pausesLocationUpdatesAutomatically = false
        manager.delegate = self
    }

    var permission: PermissionState {
        switch manager.authorizationStatus {
        case .notDetermined: return .notAsked
        case .authorizedAlways, .authorizedWhenInUse: return .granted
        case .denied, .restricted: return .denied
        @unknown default: return .denied
        }
    }

    func requestPermission() {
        manager.requestWhenInUseAuthorization()
    }

    func start() {
        wanted = true
        updateService()
    }

    func stop() {
        wanted = false
        updateService()
        latest = nil
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        guard wanted else { return }
        updateService()
        onAuthorizationChange?()
    }

    func locationManager(_ manager: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        guard updating, let location = locations.last else { return }
        latest = AOMLocation(at: SkalaTime.format(location.timestamp),
                             lat: location.coordinate.latitude, lng: location.coordinate.longitude,
                             accuracyM: location.horizontalAccuracy >= 0 ? location.horizontalAccuracy : nil,
                             speedMps: location.speed >= 0 ? location.speed : nil)
        onUpdate?()
    }

    private func updateService() {
        let shouldUpdate = wanted && permission == .granted
        guard updating != shouldUpdate else { return }
        updating = shouldUpdate
        if shouldUpdate {
            manager.startUpdatingLocation()
        } else {
            manager.stopUpdatingLocation()
            latest = nil
        }
    }
}
