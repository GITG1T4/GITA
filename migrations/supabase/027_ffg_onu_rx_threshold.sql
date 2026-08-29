-- FFG signal classification is based on ONU RX only:
-- -23.99 dBm remains normal; -24.00 dBm and below is underspec.
update bot_sa.ffg_measurement_history
set measurement_status = case
    when onu_rx_power <= -24.00 then 'ONLINE_UNDERSPEC'
    else 'ONLINE_SPEC'
end
where measurement_status in ('ONLINE_SPEC', 'ONLINE_UNDERSPEC')
  and onu_rx_power is not null
  and onu_rx_power > -100
  and onu_rx_power <> 0;

update bot_sa.ffg_service_measurements
set measurement_status = case
        when rx_power <= -24.00 then 'ONLINE_UNDERSPEC'
        else 'ONLINE_SPEC'
    end,
    updated_at = now()
where measurement_status in ('ONLINE_SPEC', 'ONLINE_UNDERSPEC')
  and rx_power is not null
  and rx_power > -100
  and rx_power <> 0;

insert into bot_sa.schema_migrations(version)
values ('027_ffg_onu_rx_threshold')
on conflict do nothing;
