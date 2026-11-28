"""Synthetic local UI only. Binds loopback; no credentials or real data."""
from pathlib import Path
from datetime import datetime
from flask import Flask,session
from ont_mission.web import blueprint
from ont_mission.tsel import TZ

def create_app():
    class DemoRepository:
        def snapshot(self):
            return [dict(no_internet=f'0000000000{i:02}',sto=sto,status=status,source_updated_at=datetime(2026,11,18,10,tzinfo=TZ),
                         result='Berminat' if i%2 else 'Belum Berhasil Dihubungi',anomaly=False)
                    for i,(sto,status) in enumerate([('PLK','open'),('PYM','assign'),('KKP','kendala'),('MTW','complete'),('KRI','close')])]
    app=Flask(__name__,template_folder=str(Path(__file__).resolve().parents[1]/'templates'));app.secret_key='local-synthetic-preview-only'
    @app.before_request
    def demo_identity():session.update(web_authenticated=True,web_username='synthetic-preview')
    app.register_blueprint(blueprint(DemoRepository(),{'synthetic-preview'},allow_insecure_local=True))
    return app

if __name__=='__main__':create_app().run(host='127.0.0.1',port=8891,debug=False)
