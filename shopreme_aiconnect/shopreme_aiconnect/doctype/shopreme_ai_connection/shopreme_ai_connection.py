import frappe
from frappe import _
from frappe.model.document import Document


WRITTEN_BY_US = ("program", "client_id", "password_mark", "connected_on", "last_used")


class ShopremeAIConnection(Document):
    def validate(self):
        if self.is_new():
            return
        if self.enabled and self.has_value_changed("enabled"):
            frappe.throw(_("A stopped connection can't be turned on again. Connect from Claude instead."))
        if self.has_value_changed("person"):
            frappe.throw(_("The person of a connection can't be changed."))
        # Only "enabled" is theirs to change. The rest is put back without a word: a form that was open while
        # Claude used the connection holds an old "last used", and must still be able to stop it.
        before = self.get_doc_before_save()
        for field in self.meta.get_valid_columns():
            if field in WRITTEN_BY_US:
                self.set(field, before.get(field))

    def on_update(self):
        if not self.enabled:
            frappe.db.delete("Shopreme AI Key", {"connection": self.name})

    def on_trash(self):
        frappe.db.delete("Shopreme AI Key", {"connection": self.name})
