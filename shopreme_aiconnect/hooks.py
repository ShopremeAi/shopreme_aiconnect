app_name = "shopreme_aiconnect"
app_title = "Shopreme AI Connect"
app_publisher = "Shopreme, Inc."
app_description = "Ask Claude about your Shopreme data"
app_email = "hello@shopreme.ai"
app_license = "agpl-3.0"

# Reads from shopreme_core, never the reverse.
required_apps = ["shopreme_core"]

after_install = "shopreme_aiconnect.setup.create_role"
after_migrate = "shopreme_aiconnect.setup.create_role"

page_renderer = "shopreme_aiconnect.http.router.Router"
auth_hooks = ["shopreme_aiconnect.http.gate.check_key"]
after_request = ["shopreme_aiconnect.http.gate.tidy_errors"]

scheduler_events = {"daily": ["shopreme_aiconnect.signin.keys.remove_expired", "shopreme_aiconnect.log.remove_old"]}

# A person can be deleted without waiting for their log entries to run out.
ignore_links_on_delete = ["Shopreme AI Log"]
