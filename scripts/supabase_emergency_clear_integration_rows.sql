-- Jalankan saat Supabase sudah bisa menerima koneksi write kembali.
-- Ini menghapus detail rows KPRO/BIMA/WFM yang paling membebani storage.
-- Ringkasan integration_runs boleh dihapus juga karena bisa terbentuk lagi pada download berikutnya.

set statement_timeout = '5min';

truncate table bot_sa.integration_data_rows restart identity;

delete from bot_sa.integration_runs
where upper(coalesce(integration, '')) in ('KPRO', 'WFM', 'BIMA');

vacuum analyze bot_sa.integration_data_rows;
vacuum analyze bot_sa.integration_runs;
