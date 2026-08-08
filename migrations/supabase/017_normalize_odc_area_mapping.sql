-- Canonical ODC keys deliberately omit ODP-/ODC- and the port suffix.
-- This matches the operational DATA sheet (for example KRI-FB).
insert into bot_sa.kpro_odc_area_mapping (odc, lokasi, area, updated_at)
select distinct on (normalized_odc)
       normalized_odc, lokasi, area, updated_at
from (
    select regexp_replace(split_part(upper(trim(odc)), '/', 1), '^(ODP|ODC)-', '') as normalized_odc,
           lokasi, area, updated_at
    from bot_sa.kpro_odc_area_mapping
) normalized
where normalized_odc <> ''
order by normalized_odc, updated_at desc
on conflict (odc) do update set
    lokasi = excluded.lokasi,
    area = excluded.area,
    updated_at = excluded.updated_at;

delete from bot_sa.kpro_odc_area_mapping
where odc <> regexp_replace(split_part(upper(trim(odc)), '/', 1), '^(ODP|ODC)-', '');
