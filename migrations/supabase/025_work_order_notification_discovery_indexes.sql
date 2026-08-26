create index if not exists work_orders_order_code_normalized_idx
    on bot_sa.work_orders (upper(trim(coalesce(order_code, ''))));

create index if not exists work_orders_first_seen_at_idx
    on bot_sa.work_orders (first_seen_at);

create index if not exists work_orders_startwork_order_code_idx
    on bot_sa.work_orders (upper(trim(coalesce(order_code, ''))), last_seen_at desc, id desc)
    where upper(trim(coalesce(kpro_status, ''))) = 'STARTWORK'
      and nullif(trim(coalesce(wonum, '')), '') is not null;
