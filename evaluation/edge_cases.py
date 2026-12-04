"""Synthetic read-only BigQuery fixtures. No physical table writes or PII."""
from src.analysis_plan import AnalysisPlan
from src.structured_sql_compiler import compile_plan
from src.semantic import catalog
from evaluation.semantic_cases import cases, d, f, event

CUSTOMER_FIXTURE = """customers AS (
SELECT id, IF(id=5, CAST(NULL AS STRING), IF(id=6, '  ', '0900000001')) AS phone,
 'nu' AS gioi_tinh, 'Hồ Chí Minh' AS tinh_thanh_moi, IF(id=10,'employee','customer') AS loai_khach,
 IF(id=11,TRUE,CAST(NULL AS BOOL)) AS khong_phan_tich
FROM UNNEST(GENERATE_ARRAY(1,15)) AS id
)"""
# (customer, order type, parent category, local datetime, wholesale)
FACT_FIXTURE = """order_items AS (
SELECT id, loai_don, parent_category, TIMESTAMP(local_time,'Asia/Ho_Chi_Minh') AS ngay_gio_don, is_ban_si
FROM UNNEST([
 STRUCT(1 AS id,'Bán' AS loai_don,'TRE EM' AS parent_category,DATETIME '2025-01-01 12:00:00' AS local_time,FALSE AS is_ban_si),
 (2,'Đổi','TRE EM',DATETIME '2025-01-01 12:00:00',FALSE),
 (3,'Trả','TRE EM',DATETIME '2025-01-01 12:00:00',FALSE),
 (4,'Bán','TRE EM',DATETIME '2025-01-01 12:00:00',FALSE),
 (4,'Bán','OTHER',DATETIME '2026-10-01 00:00:00',FALSE),
 (5,'Bán','TRE EM',DATETIME '2025-01-01 12:00:00',FALSE),
 (6,'Bán','TRE EM',DATETIME '2025-01-01 12:00:00',FALSE),
 (8,'Bán','TRE EM',DATETIME '2025-01-01 12:00:00',FALSE),
 (8,'Đổi','OTHER',DATETIME '2026-10-01 00:00:00',FALSE),
 (9,'Bán','TRE EM',DATETIME '2025-01-01 12:00:00',FALSE),
 (9,'Bán','OTHER',DATETIME '2023-01-01 12:00:00',TRUE),
 (10,'Bán','TRE EM',DATETIME '2025-01-01 12:00:00',FALSE),
 (11,'Bán','TRE EM',DATETIME '2025-01-01 12:00:00',FALSE),
 (12,'Bán','TRE EM',DATETIME '2026-10-01 00:00:00',FALSE),
 (13,'Bán','TRE EM',DATETIME '2024-11-01 00:00:00',FALSE),
 (14,'Bán','TRE EM',DATETIME '2024-10-31 23:59:59',FALSE),
 (15,'Bán','TRE EM',DATETIME '2026-09-30 23:59:59',CAST(NULL AS BOOL))
])
)"""

def edge_queries():
    kids=next(x['plan'] for x in cases() if x['id']=='TC06')
    never=AnalysisPlan(status='analysis',entity='customer',dimensions=[d('customers.id','ma_khach')],event_conditions=[event('purchased','not_exists',event_type='purchase')],sort=[{'field':'ma_khach'}])
    either=AnalysisPlan(status='analysis',entity='customer',dimensions=[d('customers.id','ma_khach')],event_conditions=[event('kids','exists',event_type='purchase',filters=[f('order_items.parent_category','eq','TRE EM')]),event('returns','exists',event_type='return',filters=[f('order_items.parent_category','eq','TRE EM')]),event('wholesale','not_exists',filters=[f('order_items.is_ban_si','eq',True)])],event_any_groups=[['kids','returns']],sort=[{'field':'ma_khach'}])
    for name,plan,expected in [('EDGE01_kids',kids,[1,8,13,15]),('EDGE02_never_purchased',never,[2,3,7]),('EDGE03_or_groups',either,[1,3,4,5,6,8,10,11,12,13,14,15])]:
        compiled=compile_plan(plan,catalog(),'data_analytics')
        sql=compiled.sql.replace('data_analytics.customers','customers').replace('data_analytics.order_items','order_items')
        yield dict(id=name,sql=f"WITH {CUSTOMER_FIXTURE}, {FACT_FIXTURE}, actual AS ({sql}) SELECT ARRAY_AGG(ma_khach ORDER BY ma_khach) AS ids FROM actual",parameters=[p.model_dump() for p in compiled.parameters],expected=expected)

if __name__=='__main__':
    import json
    print(json.dumps(list(edge_queries()),ensure_ascii=False,indent=2))
