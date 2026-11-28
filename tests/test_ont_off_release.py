import ast,json,os,sys,unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch,Mock
from scripts import ont_live_off_release as release


class OffReleaseTests(unittest.TestCase):
    def test_remote_script_python311_and_sql_are_additive_ont_only(self):
        ast.parse(release.REMOTE,feature_version=(3,11))
        release.validate_migrations(sorted(Path('migrations/ont_staging').glob('*.sql')))
        with TemporaryDirectory() as folder:
            file=Path(folder)/'bad.sql';file.write_text('delete from bot_sa.work_orders;')
            with self.assertRaises(ValueError):release.validate_migrations([file])
            file.write_text('create table bot_sa.work_orders(id int);')
            with self.assertRaises(ValueError):release.validate_migrations([file])

    def run_mock(self,apply=False,fail=False):
        with TemporaryDirectory() as folder:
            old=Path.cwd();os.chdir(folder)
            try:
                base=Path('artifacts/ont_existing_overlay_final');(base/'overlay').mkdir(parents=True)
                (base/'manifest.json').write_text(json.dumps({'overlay_sha256':{},'live_before_sha256':{}}))
                Path('migrations/ont_staging').mkdir(parents=True)
                remote=Mock(side_effect=[{}, {'backup_path':'/home/telkomak/private-test'},
                                        RuntimeError('synthetic apply failure') if fail else {},
                                        {'state':'ROLLED_BACK'} if fail else {'checks':{'all':True}}])
                with patch.object(release,'remote',remote),patch.object(release,'validate_migrations'),patch.object(release.subprocess,'run') as command,patch.object(sys,'argv',['release']+(['--apply'] if apply else [])):
                    if fail:
                        with self.assertRaises(RuntimeError):release.main()
                    else:release.main()
                return [call.args[0]['action'] for call in remote.call_args_list],command.call_count
            finally:os.chdir(old)

    def test_default_is_read_only_and_never_uploads(self):
        actions,commands=self.run_mock()
        self.assertEqual(actions,['preflight']);self.assertEqual(commands,0)

    def test_apply_failure_restores_hooks_without_drop_or_bot_restart(self):
        actions,commands=self.run_mock(apply=True,fail=True)
        self.assertEqual(actions,['preflight','backup','apply','rollback'])
        self.assertEqual(commands,1)

    def test_success_requires_verification(self):
        actions,_=self.run_mock(apply=True)
        self.assertEqual(actions,['preflight','backup','apply','verify'])
