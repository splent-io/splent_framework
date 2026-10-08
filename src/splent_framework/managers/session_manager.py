from flask_session import Session


class SessionManager:
    def __init__(self, app):
        # The framework leaves SESSION_TYPE unset on purpose: where sessions
        # live is chosen by a feature. Without one, Flask-Session fails with
        # a bare "Unrecognized value for SESSION_TYPE", which says nothing
        # about what the product is missing.
        if not app.config.get("SESSION_TYPE"):
            raise RuntimeError(
                "SESSION_TYPE is not set, so there is nowhere to keep sessions. "
                "Add a session feature to the product, either "
                "splent_feature_session_filesystem or "
                "splent_feature_session_redis, or set SESSION_TYPE in its config."
            )
        self.sess = Session()
        self.sess.init_app(app)
