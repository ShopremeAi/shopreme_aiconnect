import frappe
from frappe import _
from frappe.model.document import Document


class ShopremeAIConnection(Document):
    def validate(self):
        if self.is_new():
            return
        if self.enabled and self.has_value_changed("enabled"):
            frappe.throw(_("A stopped connection can't be turned on again. Connect from Claude instead."))
        if self.has_value_changed("person"):
            frappe.throw(_("The person of a connection can't be changed."))

    def on_update(self):
        if not self.enabled:
            frappe.db.delete("Shopreme AI Key", {"connection": self.name})

    def on_trash(self):
        frappe.db.delete("Shopreme AI Key", {"connection": self.name})
