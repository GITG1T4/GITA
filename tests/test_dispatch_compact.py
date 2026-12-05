import unittest
from datetime import date
from dispatch_compact import enrich_sections, scheduled_kpis


class CompactTests(unittest.TestCase):
    def test_roster_kpis_include_partners_exclude_libur_and_use_actual_ps(self):
        people=[dict(nik=str(i),full_name=str(i),sto='PLK',service_area='PALANGKARAYA') for i in range(1,5)]
        schedules=[dict(nik=str(i),schedule_date='2026-11-13',status='M',id=i) for i in range(1,5)]
        schedules.append(dict(nik='4',schedule_date='2026-11-13',status='L',id=9))
        wo=dict(assignment_id=1,assignment_status='ACCEPTED',canonical_order_id='A',main_technician_nik='1',partner_technician_nik='2')
        ps=dict(canonical_order_id='P',canonical_technician_nik='2',main_technician_nik='1')
        result=scheduled_kpis(people,schedules,date(2026,11,13),[wo,wo],[ps,ps])
        self.assertEqual(result['scheduled'],3)
        self.assertEqual([r['nik'] for r in result['no_wo']],['3'])
        self.assertEqual([r['nik'] for r in result['no_ps']],['1','3'])
        self.assertEqual(result['no_ps'][0]['active_count'],1)
        self.assertEqual(scheduled_kpis(people,schedules,date(2026,11,13),[],[],stos=['KRI'])['scheduled'],0)
    def test_scope_idle_and_latest_schedule(self):
        sections=[dict(service_area='SA PALANGKARAYA',technicians=[]),dict(service_area='SA MUARA TEWEH',technicians=[])]
        people=[dict(nik='1',full_name='One',sto='PLK',service_area='SA PALANGKARAYA'),dict(nik='2',full_name='Two',sto='MTW',service_area='SA MUARA TEWEH')]
        schedules=[dict(nik='1',schedule_date='2026-11-12',status='M',id=1),dict(nik='1',schedule_date='2026-11-12',status='L',id=2)]
        enrich_sections(sections,people,schedules,date(2026,11,12),['SA PALANGKARAYA'])
        self.assertEqual(len(sections[0]['technicians']),1)
        self.assertEqual(sections[0]['technicians'][0]['schedule'],'LIBUR')
        self.assertEqual(sections[1]['technicians'],[])

    def test_active_ps_counts_do_not_overlap(self):
        group=dict(nik='1',name='One',orders=[dict(assignment_status='PROGRESS',is_ps_order=False),dict(assignment_status='BLOCKED',is_kendala=True),dict(assignment_status='ACCEPTED'),dict(assignment_status='PROGRESS',is_ps_order=True)],ps=1,active_count=3)
        sections=[dict(service_area='SA PALANGKARAYA',technicians=[group])]
        enrich_sections(sections,[],[],date(2026,11,12),include_idle=False)
        self.assertEqual((group['in_progress'],group['blocked'],group['no_update']),(1,1,1))
        self.assertEqual(group['ps'],1)
        self.assertEqual(group['schedule'],'BELUM ADA JADWAL')

    def test_sto_and_category_filters_do_not_add_unrelated_idle(self):
        sections=[dict(service_area='SA PALANGKARAYA',technicians=[])]
        people=[dict(nik='1',full_name='One',sto='PLK',service_area='SA PALANGKARAYA')]
        enrich_sections(sections,people,[],date(2026,11,12),stos=['KKN'])
        self.assertFalse(sections[0]['technicians'])
        enrich_sections(sections,people,[],date(2026,11,12),include_idle=False)
        self.assertFalse(sections[0]['technicians'])
