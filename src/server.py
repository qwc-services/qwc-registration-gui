import os

from flask import Flask, json, jsonify, redirect, request
from flask_bootstrap import Bootstrap5
from flask_mail import Mail
from flask_wtf.csrf import CSRFProtect
from qwc_services_core.auth import auth_manager, get_identity, optional_auth
from qwc_services_core.runtime_config import RuntimeConfig
from qwc_services_core.tenant_handler import TenantHandler, TenantPrefixMiddleware, TenantSessionInterface

from registration_gui import RegistrationGUI

AUTH_PATH = os.environ.get('AUTH_PATH', '/auth')
SKIP_LOGIN = os.environ.get('SKIP_LOGIN', False)

# Flask application
app = Flask(__name__)

jwt = auth_manager(app)
app.secret_key = os.environ.get('JWT_SECRET_KEY', os.urandom(24))

# JWT CSRF protection conflicts with WTF CSRF protection
app.config['JWT_COOKIE_CSRF_PROTECT'] = False
app.config['WTF_CSRF_SSL_STRICT'] = os.environ.get(
    'WTF_CSRF_SSL_STRICT', 'True').lower() == 'true'

# create tenant handler
tenant_handler = TenantHandler(app.logger)
app.wsgi_app = TenantPrefixMiddleware(app.wsgi_app)
app.session_interface = TenantSessionInterface()

# enable CSRF protection
csrf = CSRFProtect(app)
# load Bootstrap extension
Bootstrap5(app)

def public_route(func):
    func.is_public = True
    return func

# Setup mailer
def mail_config_from_env(app):
    app.config['MAIL_SERVER'] = os.environ.get('MAIL_SERVER', '127.0.0.1')
    app.config['MAIL_USERNAME'] = os.environ.get('MAIL_USERNAME')
    app.config['MAIL_PASSWORD'] = os.environ.get('MAIL_PASSWORD')
    app.config['MAIL_PORT'] = int(os.environ.get('MAIL_PORT', 25))
    app.config['MAIL_USE_TLS'] = os.environ.get(
        'MAIL_USE_TLS', 'False').lower() == 'true'
    app.config['MAIL_USE_SSL'] = os.environ.get(
        'MAIL_USE_SSL', 'False').lower() == 'true'
    app.config['MAIL_DEFAULT_SENDER'] = os.environ.get('MAIL_DEFAULT_SENDER')
    app.config['MAIL_DEBUG'] = int(os.environ.get('MAIL_DEBUG', app.debug))
    app.config['MAIL_MAX_EMAILS'] = os.environ.get('MAIL_MAX_EMAILS')
    app.config['MAIL_SUPPRESS_SEND'] = os.environ.get(
        'MAIL_SUPPRESS_SEND', str(app.testing)).lower() == 'true'
    app.config['MAIL_ASCII_ATTACHMENTS'] = os.environ.get(
        'MAIL_ASCII_ATTACHMENTS', False)


mail_config_from_env(app)
mail = Mail(app)

# Load translation strings
DEFAULT_LOCALE = os.environ.get('DEFAULT_LOCALE', 'en')
translations = {}
try:
    locale = DEFAULT_LOCALE
    path = os.path.join(app.root_path, f'translations/{locale}.json')
    with open(path) as f:
        translations[locale] = json.load(f)
except Exception as e:
    app.logger.error(f"Failed to load translation strings for locale '{locale}' from {path}\n{e}")


# Setup translation helper
@app.template_filter('i18n')
def i18n(value, locale=DEFAULT_LOCALE):
    """Lookup string in translations.

    Usage:
        Python: i18n('example.path_to.string')
        Jinja2 filter for templates: 'example.path_to.string' | i18n

    :param str value: Dot-separated path to translation string
    :param str locale: Override locale (optional)
    """
    # traverse translations dict for locale
    parts = value.split('.')
    lookup = translations.get(locale, {})
    for part in parts:
        # get next lookup level, if available
        lookup = lookup.get(part) if isinstance(lookup, dict) else None
        if lookup is None:
            # return input value if not found
            lookup = value
            break

    return lookup

def auth_path_prefix():
    tenant = tenant_handler.tenant()
    config_handler = RuntimeConfig("registrationGui", app.logger, 'qwc-registration-gui.json')
    config = config_handler.tenant_config(tenant)
    auth_path = config.get('auth_service_url')
    return app.session_interface.tenant_path_prefix().rstrip("/") + "/" + auth_path.lstrip("/")


def registration_gui_handler():
    """Get or create a RegistrationGUI instance for a tenant."""
    tenant = tenant_handler.tenant()
    handler = tenant_handler.handler('registrationGui', 'registrationGui', tenant)
    if handler is None:
        handler = tenant_handler.register_handler(
            'registrationGui', tenant, RegistrationGUI(mail, i18n, app.logger))
    return handler

@app.before_request
@optional_auth
def assert_identity():
    view_func = app.view_functions.get(request.endpoint) if request.endpoint else None
    if view_func and getattr(view_func, "is_public", False):
        return

    identity = get_identity()
    if not identity:
        app.logger.info("Redirecting to login")
        prefix = auth_path_prefix()
        return redirect(prefix + f'/login?url={request.url}')

@app.route('/register', methods=['GET', 'POST'])
@optional_auth
def register():
    registration_gui = registration_gui_handler()

    return registration_gui.register(get_identity())


""" service info endpoint """
@app.route("/service_info")
@public_route
def service_info():
    return jsonify({
        "name": "registrationGui"
    })

""" schema endpoint """
@app.route("/schema.json")
@public_route
def config_schema():
    with open(RuntimeConfig.schema_path('qwc-registration-gui.json')) as fh:
        return jsonify(json.load(fh))

""" config validation endpoint """
@app.route("/validate_config", methods=['POST'])
@public_route
@csrf.exempt
def validate_config():
    handler = RuntimeConfig("registrationGui", app.logger, 'qwc-registration-gui.json')
    config = request.get_json()
    if config is None:
        return jsonify({"errors": "Invalid or missing JSON payload"}), 400

    return jsonify(handler.validate(config))

""" readyness probe endpoint """
@app.route("/ready", methods=['GET'])
@public_route
def ready():
    return jsonify({"status": "OK"})


""" liveness probe endpoint """
@app.route("/healthz", methods=['GET'])
@public_route
def healthz():
    return jsonify({"status": "OK"})


# local webserver
if __name__ == '__main__':
    print("Starting QWC Registration GUI...")
    from flask_cors import CORS
    CORS(app)
    app.run(host='localhost', port=os.environ.get("FLASK_RUN_PORT", 5000), debug=True)
