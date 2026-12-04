"""Approved intent fixtures and independently written SQL references.

These plans test compiler semantics, not natural-language model interpretation.
Run scripts/run_semantic_eval.py for read-only BigQuery comparison.
"""
from src.analysis_plan import AnalysisPlan


def f(field, operator, value):
    return dict(field=field, operator=operator, value=value)


def d(field,alias=None,time_grain=None):
    return dict(field=field,alias=alias,time_grain=time_grain)


def m(name,alias=None,scope=None):
    return dict(name=name,alias=alias,scope=scope)


def period(start,end):
    return dict(field='order_items.ngay_gio_don',start=start,end=end)


def scope(name,start=None,end=None,category=None,parent=None):
    filters=[]
    if category: filters.append(f('order_items.category','eq',category))
    if parent: filters.append(f('order_items.parent_category','eq',parent))
    return dict(name=name,source='order_items',event_type='purchase',filters=filters,time_range=period(start,end) if start else None)


def event(name,quantifier,scope=None,filters=None,event_type=None):
    return dict(name=name,source='order_items',quantifier=quantifier,scope=scope,filters=filters or [],event_type=event_type)


def calc(alias,operation,field,scope=None,output_type='native'):
    return dict(alias=alias,operation=operation,field=field,scope=scope,output_type=output_type)


def case(id,question,plan,reference):
    return dict(id=id,question=question,plan=AnalysisPlan.model_validate(dict(status='analysis',**plan)),reference_sql=reference)


def cases(dataset='data_analytics'):
    oi=f'{dataset}.order_items'; c=f'{dataset}.customers'
    ts=lambda day:f"TIMESTAMP('{day}', 'Asia/Ho_Chi_Minh')"
    date_month="DATE_TRUNC(DATE(ngay_gio_don, 'Asia/Ho_Chi_Minh'), MONTH)"
    sales_2025=f"loai_don='Bán' AND ngay_gio_don >= {ts('2025-01-01')} AND ngay_gio_don < {ts('2026-01-01')}"
    base=dict(entity='sales',metrics=[m('sales_amount','doanh_thu')],dimensions=[d('order_items.ngay_gio_don','thang','month')],concepts=['valid_sale'],time_range=period('2025-01-01','2026-01-01'),sort=[dict(field='thang',direction='asc')])
    yield case('TC01','Phân tích doanh thu đơn Bán theo từng tháng năm 2025. Sắp xếp tăng dần theo tháng.',base,f'SELECT {date_month} AS thang, SUM(thanh_tien) AS doanh_thu FROM {oi} WHERE {sales_2025} GROUP BY thang ORDER BY thang')
    yield case('TC02','Phân tích doanh thu đơn Bán theo tháng năm 2025 chia theo Offline, Online, Ecom, S2D, TTTM.',{**base,'dimensions':base['dimensions']+[d('order_items.kenh','kenh')],'filters':[f('order_items.kenh','in',['Offline','Online','Ecom','S2D','TTTM'])],'sort':[dict(field='thang'),dict(field='kenh')]},f"SELECT {date_month} AS thang, kenh, SUM(thanh_tien) AS doanh_thu FROM {oi} WHERE {sales_2025} AND kenh IN ('Offline','Online','Ecom','S2D','TTTM') GROUP BY thang,kenh ORDER BY thang,kenh")
    ref=f'''WITH monthly AS (SELECT {date_month} thang, SUM(thanh_tien) AS doanh_thu FROM {oi} WHERE loai_don='Bán' AND ngay_gio_don >= {ts('2024-12-01')} AND ngay_gio_don < {ts('2026-01-01')} GROUP BY thang), filled AS (SELECT month AS thang, COALESCE(m.doanh_thu,0) AS doanh_thu FROM UNNEST(GENERATE_DATE_ARRAY(DATE '2024-12-01',DATE '2025-12-01',INTERVAL 1 MONTH)) month LEFT JOIN monthly m ON m.thang=month), prev AS (SELECT thang,doanh_thu,LAG(doanh_thu) OVER(ORDER BY thang) AS doanh_thu_previous FROM filled) SELECT thang,doanh_thu,doanh_thu_previous,doanh_thu-doanh_thu_previous AS doanh_thu_change,100*SAFE_DIVIDE(doanh_thu-doanh_thu_previous,doanh_thu_previous) AS doanh_thu_change_pct FROM prev WHERE thang>=DATE '2025-01-01' ORDER BY thang'''
    yield case('TC03','Theo từng tháng năm 2025, tính tổng doanh thu đơn Bán, chênh lệch và tỷ lệ so với tháng liền trước.',{**base,'comparison':dict(mode='previous_period',metric='sales_amount')},ref)
    yield case('TC04','Tính doanh thu và tỷ lệ đóng góp doanh thu của từng nhóm kênh vào tổng doanh thu năm 2025.',{**base,'dimensions':[d('order_items.kenh','kenh')],'metrics':[m('sales_amount','doanh_thu'),m('revenue_contribution_pct')],'sort':[dict(field='doanh_thu',direction='desc')]},f'''WITH by_channel AS (SELECT kenh,SUM(thanh_tien) doanh_thu FROM {oi} WHERE {sales_2025} GROUP BY kenh) SELECT kenh,doanh_thu,100*SAFE_DIVIDE(doanh_thu,(SELECT SUM(doanh_thu) FROM by_channel)) revenue_contribution_pct FROM by_channel ORDER BY doanh_thu DESC''')
    cs=[f('customers.gioi_tinh','eq','nu'),f('customers.tinh_thanh_moi','in',['Hồ Chí Minh','Hà Nội','Đồng Nai']),f('customers.loai_khach','ne','employee'),f('customers.khong_phan_tich','eq',False)]
    cdims=[d('customers.id','ma_khach'),d('customers.phone','phone'),d('customers.tinh_thanh_moi','tinh_thanh')]
    no_wholesale=event('wholesale','not_exists',filters=[f('order_items.is_ban_si','eq',True)])
    excluded=event('recent','not_exists','excluded')
    excluded_scope=scope('excluded','2026-10-01','2026-12-01')
    recent_sql=f"SELECT DISTINCT id FROM {oi} WHERE loai_don='Bán' AND ngay_gio_don >= {ts('2026-10-01')} AND ngay_gio_don < {ts('2026-12-01')}"
    wholesale_sql=f'SELECT DISTINCT id FROM {oi} WHERE is_ban_si=TRUE'
    customer_where="c.gioi_tinh='nu' AND c.tinh_thanh_moi IN ('Hồ Chí Minh','Hà Nội','Đồng Nai') AND c.loai_khach!='employee' AND NOT COALESCE(c.khong_phan_tich,FALSE)"
    sort=[dict(field='ma_khach')]
    purchase=f"loai_don='Bán' AND ngay_gio_don >= {ts('2024-11-01')} AND ngay_gio_don < {ts('2026-10-01')}"
    ref=f'''WITH selected AS (SELECT DISTINCT id FROM {oi} WHERE {purchase}), recent AS ({recent_sql}), wholesale AS ({wholesale_sql}), amounts AS (SELECT id,COUNT(DISTINCT ma_don) tong_so_don,SUM(thanh_tien) tong_doanh_thu,DATE(MAX(ngay_gio_don),'Asia/Ho_Chi_Minh') ngay_mua_gan_nhat FROM {oi} WHERE loai_don='Bán' GROUP BY id) SELECT c.id ma_khach,c.phone,c.tinh_thanh_moi tinh_thanh,a.tong_so_don,a.tong_doanh_thu,a.ngay_mua_gan_nhat FROM {c} c JOIN selected s ON c.id=s.id LEFT JOIN recent r ON c.id=r.id LEFT JOIN wholesale w ON c.id=w.id JOIN amounts a ON c.id=a.id WHERE {customer_where} AND c.ngay_sinh BETWEEN DATE '1986-01-01' AND DATE '1998-12-31' AND r.id IS NULL AND w.id IS NULL ORDER BY ma_khach'''
    yield case('TC05','Lọc khách nữ sinh 1986–1998 ở 3 tỉnh, từng có đơn Bán từ 01/11/2024 đến 30/09/2026, không mua tháng 10–11/2026, loại nhân viên, khách sỉ, khách không phân tích. Trả mã, phone, tỉnh, tổng đơn và doanh thu toàn lịch sử, ngày mua gần nhất.',dict(entity='customer',dimensions=cdims,metrics=[m('sales_order_count','tong_so_don','lifetime'),m('sales_amount','tong_doanh_thu','lifetime')],calculations=[calc('ngay_mua_gan_nhat','max','order_items.ngay_gio_don','lifetime','date')],filters=cs+[f('customers.ngay_sinh','between',['1986-01-01','1998-12-31'])],scopes=[scope('purchase','2024-11-01','2026-10-01'),excluded_scope,scope('lifetime')],event_conditions=[event('purchased','exists','purchase'),excluded,no_wholesale],sort=sort),ref)
    ref=f'''WITH selected AS (SELECT DISTINCT id FROM {oi} WHERE {purchase} AND parent_category='TRE EM'), recent AS ({recent_sql}), wholesale AS ({wholesale_sql}) SELECT c.id ma_khach,c.phone,c.tinh_thanh_moi tinh_thanh FROM {c} c JOIN selected s ON c.id=s.id LEFT JOIN recent r ON c.id=r.id LEFT JOIN wholesale w ON c.id=w.id WHERE {customer_where} AND r.id IS NULL AND w.id IS NULL AND NULLIF(TRIM(c.phone),'') IS NOT NULL ORDER BY ma_khach'''
    yield case('TC06','Tìm khách hàng nữ từng mua TRE EM 01/11/2024–30/09/2026, không có đơn Bán tháng 10–11/2026; có phone, ở HCM/HN/Đồng Nai, không nhân viên, khách sỉ, không phân tích.',dict(entity='customer',dimensions=cdims,concepts=['customer_with_phone'],filters=cs,scopes=[scope('kids','2024-11-01','2026-10-01',parent='TRE EM'),excluded_scope],event_conditions=[event('purchased_kids','exists','kids'),excluded,no_wholesale],sort=sort),ref)
    pqt_filter=f"loai_don='Bán' AND category='PHIEU QUA TANG (PQT)' AND ngay_gio_don >= {ts('2024-01-01')} AND ngay_gio_don < {ts('2026-10-01')}"
    ref=f'''WITH pqt AS (SELECT id,DATE(MAX(ngay_gio_don),'Asia/Ho_Chi_Minh') ngay_mua_pqt_gan_nhat,SUM(thanh_tien) tong_tien_pqt FROM {oi} WHERE {pqt_filter} GROUP BY id), recent AS ({recent_sql}), lifetime AS (SELECT id,SUM(thanh_tien) tong_doanh_thu_toan_lich_su FROM {oi} WHERE loai_don='Bán' GROUP BY id) SELECT c.id ma_khach,c.phone,c.tinh_thanh_moi tinh_thanh,l.tong_doanh_thu_toan_lich_su,p.ngay_mua_pqt_gan_nhat,p.tong_tien_pqt FROM {c} c JOIN pqt p ON c.id=p.id LEFT JOIN recent r ON c.id=r.id JOIN lifetime l ON c.id=l.id WHERE r.id IS NULL ORDER BY ma_khach'''
    yield case('TC07','Lọc khách từng mua PQT 01/01/2024–30/09/2026, không có đơn Bán tháng 10–11/2026. Trả mã, phone, tỉnh, ngày mua PQT gần nhất, tiền PQT trong kỳ, doanh thu toàn lịch sử.',dict(entity='customer',dimensions=cdims,metrics=[m('sales_amount','tong_doanh_thu_toan_lich_su','lifetime')],calculations=[calc('ngay_mua_pqt_gan_nhat','max','order_items.ngay_gio_don','pqt','date'),calc('tong_tien_pqt','sum','order_items.thanh_tien','pqt')],scopes=[scope('pqt','2024-01-01','2026-10-01',category='PHIEU QUA TANG (PQT)'),excluded_scope,scope('lifetime')],event_conditions=[event('purchased_pqt','exists','pqt'),excluded],sort=sort),ref)
