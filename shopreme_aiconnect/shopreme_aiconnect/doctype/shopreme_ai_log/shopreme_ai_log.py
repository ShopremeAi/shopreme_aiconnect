import frappe
from frappe import _
from frappe.model.document import Document


class ShopremeAILog(Document):
    def validate(self):
        if not self.is_new():
            frappe.throw(_("The AI log can't be changed."))
