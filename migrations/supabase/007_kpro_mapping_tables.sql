create table if not exists bot_sa.kpro_sto_mapping (
    sto2 text primary key,
    branch text,
    sub_branch text,
    service_area text,
    updated_at timestamptz default now()
);

create table if not exists bot_sa.kpro_odc_area_mapping (
    odc text primary key,
    lokasi text,
    area text,
    updated_at timestamptz default now()
);

create index if not exists kpro_sto_mapping_service_area_idx
    on bot_sa.kpro_sto_mapping (service_area);

create index if not exists kpro_odc_area_mapping_area_idx
    on bot_sa.kpro_odc_area_mapping (area);
