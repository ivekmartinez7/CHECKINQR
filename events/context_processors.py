from .models import Event


def get_selected_event(request):
    event_id = request.session.get('selected_event_id') if hasattr(request, 'session') else None
    if event_id:
        event = Event.objects.filter(pk=event_id).first()
        if event is not None:
            return event
    return Event.get_active()


def active_event_context(request):
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated or not (user.is_staff or user.is_superuser):
        return {}
    return {
        'current_event': get_selected_event(request),
        'all_events': list(Event.objects.all()),
    }
