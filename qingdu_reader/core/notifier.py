from __future__ import annotations


class Notifier:
    def __init__(self, app_id: str = "Qingdu.Reader"):
        self.app_id = app_id

    def notify(self, title: str, message: str) -> None:
        try:
            from winotify import Notification

            toast = Notification(app_id=self.app_id, title=title, msg=message, duration="long")
            toast.show()
        except Exception:
            # The UI also shows modal messages for important reminders.
            return
