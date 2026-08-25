begin;

with mapping(old_value, new_value) as (
    values
        ('ASSURANCE [SEKTOR]', 'TEKNISI_B2C'),
        ('TEKNISI_ASSURANCE', 'TEKNISI_B2C'),
        ('ASSURANCE B2C', 'TEKNISI_B2C'),
        ('PROVISIONING', 'TEKNISI_PROVISIONING'),
        ('TEKNISI_PROV', 'TEKNISI_PROVISIONING'),
        ('NODE B', 'TEKNISI_TSEL'),
        ('TEKNISI_NODE B', 'TEKNISI_TSEL'),
        ('TEKNISI_NODEB', 'TEKNISI_TSEL'),
        ('BGES SPBU', 'TEKNISI_SPBU'),
        ('MTEL', 'TEKNISI_MITRATEL'),
        ('TEKNISI_MTEL', 'TEKNISI_MITRATEL'),
        ('MT MYREP', 'TEKNISI_PROV_MYREPUBLIC'),
        ('TEKNISI_MYREP', 'TEKNISI_PROV_MYREPUBLIC'),
        ('WIFI ID', 'TEKNISI_WIFI'),
        ('WILSUS', 'TEKNISI_WILSUS'),
        ('MAINTENANCE', 'TEKNISI_MAINTENANCE'),
        ('BGES CCAN', 'TEKNISI_BGES_SERVICES'),
        ('TEKNISI_FTM', 'TEKNISI_BGES_SERVICES')
), candidates as (
    select technician.*, mapping.new_value
    from bot_sa.technicians technician
    join mapping on upper(btrim(coalesce(technician.job_id_real, ''))) = mapping.old_value
    where technician.job_id_real is distinct from mapping.new_value
)
insert into bot_sa.technician_profile_audit (
    technician_id, changed_by, change_source, before_data, after_data
)
select
    id,
    'codex-migration-021',
    'REAL_JOB_NORMALIZATION',
    to_jsonb(candidates) - 'new_value',
    jsonb_set(to_jsonb(candidates) - 'new_value', '{job_id_real}', to_jsonb(new_value))
from candidates;

with mapping(old_value, new_value) as (
    values
        ('ASSURANCE [SEKTOR]', 'TEKNISI_B2C'),
        ('TEKNISI_ASSURANCE', 'TEKNISI_B2C'),
        ('ASSURANCE B2C', 'TEKNISI_B2C'),
        ('PROVISIONING', 'TEKNISI_PROVISIONING'),
        ('TEKNISI_PROV', 'TEKNISI_PROVISIONING'),
        ('NODE B', 'TEKNISI_TSEL'),
        ('TEKNISI_NODE B', 'TEKNISI_TSEL'),
        ('TEKNISI_NODEB', 'TEKNISI_TSEL'),
        ('BGES SPBU', 'TEKNISI_SPBU'),
        ('MTEL', 'TEKNISI_MITRATEL'),
        ('TEKNISI_MTEL', 'TEKNISI_MITRATEL'),
        ('MT MYREP', 'TEKNISI_PROV_MYREPUBLIC'),
        ('TEKNISI_MYREP', 'TEKNISI_PROV_MYREPUBLIC'),
        ('WIFI ID', 'TEKNISI_WIFI'),
        ('WILSUS', 'TEKNISI_WILSUS'),
        ('MAINTENANCE', 'TEKNISI_MAINTENANCE'),
        ('BGES CCAN', 'TEKNISI_BGES_SERVICES'),
        ('TEKNISI_FTM', 'TEKNISI_BGES_SERVICES')
)
update bot_sa.technicians technician
set job_id_real = mapping.new_value,
    updated_at = now()
from mapping
where upper(btrim(coalesce(technician.job_id_real, ''))) = mapping.old_value
  and technician.job_id_real is distinct from mapping.new_value;

insert into bot_sa.schema_migrations (version)
values ('021_normalize_technician_real_jobs')
on conflict do nothing;

commit;
