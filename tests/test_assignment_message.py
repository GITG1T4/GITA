import unittest,ast,html
from pathlib import Path
from assignment_message import assignment_instruction_lines as render
class MessageTests(unittest.TestCase):
 def test_optional_fields(self):
  for value in [{},{'priority':'NORMAL'},{'priority':'LOW','note':'  '}]:self.assertEqual(render(value),[])
  self.assertEqual(len(render({'priority':'HIGH'})),1)
  self.assertIn('URGENT',render({'priority':'urgent','note':'Tewah'})[0]);self.assertEqual(len(render({'priority':'URGENT','note':'Tewah'})),2)
  self.assertIn('&lt;urgent&gt;',render({'note':'<urgent>'})[0])
 def test_web_and_bot_builders_share_rules(self):
  for file,name in [('web_app.py','build_work_order_assignment_message'),('bot.py','build_bot_assignment_message')]:
   node=next(n for n in ast.parse(Path(file).read_text(encoding='utf-8')).body if isinstance(n,ast.FunctionDef) and n.name==name)
   env={'Any':object,'html':html,'escape':html.escape,'build_full_work_order_lines':lambda _:[]}
   exec(compile(ast.Module(body=[node],type_ignores=[]),file,'exec'),env)
   build=env[name]
   self.assertNotIn('Prioritas:',build({'priority':'NORMAL'}))
   message=build({'priority':'HIGH','note':'Tewah <test>'})
   self.assertEqual(message.count('Prioritas: HIGH'),1);self.assertEqual(message.count('Catatan Korlap:'),1);self.assertIn('Tewah &lt;test&gt;',message)
if __name__=='__main__':unittest.main()
