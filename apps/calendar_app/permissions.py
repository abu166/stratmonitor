def can_view_personal_event(user, event):
    return user.is_authenticated and user.is_active and event.user_id == user.pk


can_edit_personal_event = can_delete_personal_event = can_view_personal_event
