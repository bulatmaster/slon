"""Enable a relay route for an already paired device without changing other routes."""
import os

try:
    from . import relay_manager
except ImportError:
    import relay_manager


def enable(device_id, registry, pending, *, relay=relay_manager):
    lockfd = pending.session_lock()
    try:
        device = next((item for item in registry.list() if item['id'] == device_id), None)
        if device is None or device.get('provisional'):
            raise ValueError('Устройство не найдено или ещё не подтверждено')
        config = relay.current()
        # Resolve before changing authorization so a failure cannot disturb an
        # existing route. Credentials and service IDs may change independently
        # of the endpoint that the phone uses.
        route = relay.route(relay=config)
        previously_active = same_authorization(device.get('public_route'), route)
        pending.add(device_id, config, purpose='route-update', route=route)
        saved = False
        try:
            relay.change_key('add', device_id, device['public_key'], relay=config)
            registry.set_route(device_id, config, route)
            saved = True
            pending.remove(device_id, config)
            return route
        except Exception:
            if not saved and not previously_active:
                try:
                    pending.add(device_id, config, purpose='remove-port')
                    relay.change_key('remove-port', device_id, relay=config)
                    pending.remove(device_id, config)
                except Exception:
                    pass
            raise
    finally:
        os.close(lockfd)


def same_authorization(first, second):
    """Whether two public routes share a relay key's permitopen entry."""
    return (isinstance(first, dict) and isinstance(second, dict)
            and bool(first.get('jumpFingerprint'))
            and first.get('jumpFingerprint') == second.get('jumpFingerprint')
            and first.get('host') == second.get('host') == '127.0.0.1'
            and first.get('port') == second.get('port'))
