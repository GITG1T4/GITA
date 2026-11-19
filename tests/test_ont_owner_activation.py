import ast,json,unittest
from scripts.ont_activate_owner import owner_updates,REMOTE


class OwnerActivationTests(unittest.TestCase):
    def test_only_existing_owner_dashboard_enabled(self):
        cfg={'WEB_AUTH_ENABLED':'true','WEB_LOGIN_USERNAME':'synthetic-owner','TELEGRAM_OWNER_CHAT_ID':'123'}
        result=owner_updates(cfg)
        self.assertEqual(json.loads(result['ONT_WEB_ACTORS_JSON']),{'synthetic-owner':123})
        self.assertEqual(result['ONT_ENABLED'],'true');self.assertEqual(result['ONT_DASHBOARD_ENABLED'],'true')
        for key in ('ONT_PORTAL_ENABLED','ONT_SEND_ENABLED','ONT_TACTICAL_ENABLED','ONT_QUEUE_API_ENABLED','ONT_IMPORT_WORKER_ENABLED'):
            self.assertEqual(result[key],'false')
        self.assertFalse(any('PASSWORD' in k or 'SECRET' in k for k in result))

    def test_missing_or_invalid_owner_refused(self):
        for cfg in ({},{'WEB_AUTH_ENABLED':'false','WEB_LOGIN_USERNAME':'owner','TELEGRAM_OWNER_CHAT_ID':'123'},
                    {'WEB_AUTH_ENABLED':'true','WEB_LOGIN_USERNAME':'owner','TELEGRAM_OWNER_CHAT_ID':'-100123'}):
            with self.assertRaises(ValueError):owner_updates(cfg)

    def test_server_code_is_python311_compatible(self):
        ast.parse(REMOTE,feature_version=(3,11))
