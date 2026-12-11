import ast
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch,AsyncMock
import bot_menu as menu

class MenuTests(unittest.TestCase):
    def test_all_registered_commands_are_documented(self):
        names=set()
        for file in ('bot.py','kpro_n8n_bot.py'):
            for node in ast.walk(ast.parse(Path(file).read_text(encoding='utf-8-sig'))):
                if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id=='CommandHandler' and node.args and isinstance(node.args[0],ast.Constant):names.add(node.args[0].value)
        self.assertEqual(names-({r[0] for r in menu.CATALOG}|set(menu.ALIASES)),set())
    def test_roles_and_limits(self):
        public={r[0] for r in menu.entries('all')};operator={r[0] for r in menu.entries('operator')}
        self.assertNotIn('restartall',operator)
        self.assertNotIn('kpron8nlogin',public)
        self.assertIn('kpron8nlogin',operator)
        self.assertNotIn('laporanprogres',{r[0] for r in menu.entries('owner')})
        for role in ('all','operator','owner','primary'):
            rows=menu.entries(role)
            self.assertLessEqual(len(rows),100)
            self.assertEqual(len(rows),len({r[0] for r in rows}))
            for category in ['home',*menu.LABELS]:
                text,keyboard=menu.page(role,category)
                self.assertLess(len(text),4096)
    def test_ont_commands_follow_access(self):
        public={r[0] for r in menu.entries('all')};primary={r[0] for r in menu.entries('primary')}
        self.assertTrue({'replace','ontcari'}<=public)
        self.assertTrue({'ontupload','ontexport','bimadownload'}.isdisjoint(public))
        self.assertTrue({'ontupload','ontexport','ontlist','bimadownload','offtactical'}<=primary)
        self.assertIn('/replacebnt',menu.page('all','ont')[0])
    def test_unauthorized_category_falls_back(self):
        text,_=menu.page('all','admin')
        self.assertNotIn('/restartall',text)

class TelegramMenuTests(unittest.IsolatedAsyncioTestCase):
    async def test_private_and_group_scopes(self):
        api=SimpleNamespace(build_owner_chat_ids=lambda:('1',),get_primary_owner_chat_id=lambda:'1',build_kpro_operator_chat_ids=lambda:('1','2'),GROUP_CHAT_ID='-1003',WORK_ORDER_NEW_GROUP_CHAT_ID='-1003')
        client=SimpleNamespace(set_my_commands=AsyncMock())
        with patch.object(menu,'api_module',return_value=api):await menu.publish_commands(client)
        self.assertEqual(client.set_my_commands.call_count,5)
        calls=client.set_my_commands.call_args_list
        self.assertNotIn('restartall',{c.command for c in calls[0].args[0]})
        self.assertIn('kpron8nlogin',{c.command for c in calls[-1].args[0]})
