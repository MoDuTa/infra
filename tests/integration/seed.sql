BEGIN;
SET LOCAL search_path TO :"schema";
INSERT INTO admin_area (district_code,admin_dong_code,district_name,admin_dong_name,is_active)
VALUES (:'district', :'dong', '시험구', '시험동', true);
INSERT INTO tenant_snapshot (region_name, info_change_no) VALUES (:'city',1);
INSERT INTO station (station_id,station_name,address,latitude,longitude,district_code,admin_dong_code,rack_count,status)
VALUES (:'id', :'name', '합성 주소', :lat, :lon, :'district', :'dong', 10, 'OPERATING');
INSERT INTO beacon (beacon_id,station_id,installed_at) VALUES (:'tenant' || '-B001', :'id', now());
INSERT INTO station_inventory (station_id,available_count,stock_revision,stock_changed_at,applied_at)
VALUES (:'id', :stock, 1, now(), now());
COMMIT;
