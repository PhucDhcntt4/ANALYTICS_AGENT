from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.table import Table, TableStyleInfo


ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / "outputs" / "agent_complex_test_cases"
OUTPUT_PATH = OUTPUT_DIR / "Analytics_Agent_Complex_Test_Cases.xlsx"

NAVY = "17365D"
BLUE = "2F75B5"
PURPLE = "6C5CE7"
LIGHT_BLUE = "DDEBF7"
LIGHT_PURPLE = "ECE9FF"
LIGHT_GRAY = "F3F6FA"
MID_GRAY = "D9E2F3"
DARK = "1F2937"
WHITE = "FFFFFF"
GREEN = "E2F0D9"
RED = "FCE4D6"
AMBER = "FFF2CC"
THIN_GRAY = Side(style="thin", color="D9E2F3")


CASES = [
    (1, "Campaign khách hàng", "Rất cao", "Lọc khách hàng nữ ở Hồ Chí Minh, Hà Nội hoặc Đồng Nai, sinh từ năm 1986 đến 1998, từng có đơn Bán từ ngày 01/11/2024 nhưng không mua hàng từ ngày 01/10/2026 đến hết tháng 11/2026. Loại nhân viên, khách sỉ và khách bị đánh dấu không phân tích. Trả mã khách hàng, phone, tỉnh thành, ngày mua gần nhất, tổng số đơn và tổng doanh thu.", "Giới tính nu; ba tỉnh; năm sinh 1986–1998; có lịch sử mua; không mua trong kỳ loại trừ; loại employee, is_ban_si và khong_phan_tich.", "customers, order_items", "CTE khách hợp lệ, CTE lịch sử mua, aggregate theo khách, anti-join/flag loại trừ", "Danh sách khách kèm phone, tỉnh, lần mua gần nhất, số đơn và doanh thu"),
    (2, "Campaign khách hàng", "Rất cao", "Tìm khách hàng nữ từng mua sản phẩm thuộc danh mục cha TRE EM từ ngày 01/11/2024 đến hết tháng 09/2026, nhưng không có đơn Bán từ ngày 01/10/2026 đến ngày 30/11/2026. Chỉ lấy khách có phone, ở Hồ Chí Minh, Hà Nội hoặc Đồng Nai, không phải nhân viên, không phải khách sỉ và không thuộc nhóm không phân tích.", "parent_category = TRE EM; có phone; ba tỉnh; lịch sử mua trước kỳ; không mua từ 10/2026.", "customers, order_items", "CTE flags theo customer_id, HAVING/MAX, anti-join", "Danh sách khách đủ điều kiện campaign trẻ em"),
    (3, "Campaign khách hàng", "Rất cao", "Lọc khách hàng từng mua sản phẩm thuộc danh mục PHIEU QUA TANG (PQT) từ ngày 01/01/2024 đến hết ngày 30/09/2026, nhưng không phát sinh đơn Bán trong tháng 10 và tháng 11/2026. Trả mã khách, phone, tỉnh thành, ngày mua PQT gần nhất, tổng tiền đã mua PQT và tổng doanh thu toàn bộ lịch sử.", "category = PHIEU QUA TANG (PQT); không có đơn Bán từ 10/2026; tách doanh thu PQT và doanh thu toàn lịch sử.", "customers, order_items", "Conditional aggregation, MAX theo điều kiện, exclusion flags", "Một dòng mỗi khách với ngày PQT gần nhất và hai chỉ tiêu doanh thu"),
    (4, "Campaign khách hàng", "Rất cao", "Lọc khách nữ thỏa ít nhất một trong các điều kiện sau: mua trong tháng 11/2024, mua trong tháng 11/2025, từng mua sản phẩm trẻ em từ ngày 01/11/2024 hoặc từng mua phiếu quà tặng từ ngày 01/01/2024. Sau đó loại khách có đơn Bán từ ngày 01/10/2026, khách ngoài Hồ Chí Minh, Hà Nội và Đồng Nai, nhân viên, khách sỉ, khách không phân tích và khách dưới 22 tuổi. Trả mã khách, phone và các cờ cho biết khách thỏa nhóm điều kiện nào.", "Bốn nhóm chọn kết hợp OR; mọi điều kiện loại trừ áp dụng chung; trả cờ lý do được chọn.", "customers, order_items", "CTE entity_flags, LOGICAL_OR/MAX, ngoặc OR chính xác, anti-join", "Danh sách khách và bốn cờ điều kiện campaign"),
    (5, "TMĐT và kênh bán", "Rất cao", "Lập báo cáo khách hàng sàn TMĐT theo từng tháng từ tháng 01/2026 đến tháng 10/2026. Mỗi tháng trả tổng số khách duy nhất, số có phone, số không có phone, khách mới, khách cũ, khách cũ có lần mua gần nhất thuộc Offline, Online, E-commerce, S2D hoặc TTTM, số từng mua ở nguồn khác, số khách ở Hồ Chí Minh, Hà Nội và Đồng Nai.", "Cohort sale/Ecom theo tháng; khách mới theo đơn đầu tiên toàn lịch sử; nguồn gần nhất trước cuối từng tháng.", "customers, order_items", "CTE months/cohort, ROW_NUMBER, conditional aggregation, window functions", "Một dòng mỗi tháng với đầy đủ 15 nhóm chỉ tiêu"),
    (6, "TMĐT và kênh bán", "Cao", "So sánh Shopee, TikTok, Lazada và Tiki trong năm 2025 theo số đơn Bán, số khách duy nhất, tổng số lượng sản phẩm, doanh thu, AOV và tỷ trọng doanh thu. Sắp xếp giảm dần theo doanh thu.", "kenh = Ecom; phân loại sàn bằng cua_hang; Shopee gồm hai giá trị cửa hàng; chỉ loai_don Bán.", "customers, order_items", "CASE chuẩn hóa sàn, GROUP BY, COUNT DISTINCT, window SUM", "Bốn sàn với doanh thu, đơn, khách, AOV và tỷ trọng"),
    (7, "TMĐT và kênh bán", "Rất cao", "Tìm khách đã mua hàng trên ít nhất hai trong bốn sàn Shopee, TikTok, Lazada và Tiki trong năm 2025. Trả mã khách, số sàn từng mua, danh sách sàn, tổng số đơn, tổng doanh thu và sàn có doanh thu cao nhất của từng khách.", "Đếm DISTINCT sàn theo khách; yêu cầu ít nhất hai sàn; xếp hạng sàn theo doanh thu từng khách.", "customers, order_items", "CTE platform_sales, STRING_AGG, ROW_NUMBER theo khách", "Một dòng mỗi khách đa sàn và sàn đóng góp cao nhất"),
    (8, "TMĐT và kênh bán", "Rất cao", "Trong số khách mua E-commerce trong năm 2025, hãy phân tích lần mua gần nhất trước năm 2025 thuộc kênh nào: Offline, Online, E-commerce, S2D hay TTTM. Trả số khách và tỷ trọng của từng nhóm nguồn cũ.", "Cohort Ecom năm 2025; tìm đơn Bán gần nhất trước 01/01/2025; nhóm theo nguồn cũ.", "customers, order_items", "CTE cohort, ROW_NUMBER lần mua gần nhất, window SUM cho tỷ trọng", "Số khách và tỷ trọng theo năm nhóm nguồn trước đó"),
    (9, "TMĐT và kênh bán", "Rất cao", "Theo từng tháng năm 2025, tính số khách mới có đơn Bán hợp lệ đầu tiên trên E-commerce. Phân chia theo Shopee, TikTok, Lazada và Tiki dựa trên đơn đầu tiên, đồng thời tính tỷ trọng khách mới của từng sàn trong tháng.", "Đơn đầu tiên phải tìm trên toàn lịch sử trước khi lọc năm; sàn lấy từ chính đơn đầu tiên.", "customers, order_items", "Order-grain CTE, ROW_NUMBER, monthly grouping, window tỷ trọng", "Mỗi tháng và sàn có khách mới cùng tỷ trọng"),
    (10, "Doanh thu và tăng trưởng", "Rất cao", "Phân tích doanh thu đơn Bán theo từng tháng năm 2025, chia theo Offline, Online, Ecom, S2D và TTTM. Với mỗi nhóm kênh, hiển thị doanh thu tháng, chênh lệch tiền và tỷ lệ tăng hoặc giảm so với tháng liền trước.", "Nhóm tháng theo giờ Việt Nam; phân vùng LAG theo kênh; chỉ đơn Bán.", "customers, order_items", "Monthly aggregate, LAG PARTITION BY kenh, NULLIF", "Mỗi tháng/kênh có doanh thu, chênh lệch và tăng trưởng %"),
    (11, "Doanh thu và tăng trưởng", "Rất cao", "So sánh doanh thu từng tháng của năm 2025 với cùng tháng năm 2024. Trả doanh thu hai năm, chênh lệch tiền, tỷ lệ tăng trưởng và đánh dấu tháng tăng hoặc giảm. Chỉ tính đơn Bán và loại khách không phân tích.", "Đối chiếu cùng số tháng giữa hai năm; loại khong_phan_tich; giữ tháng thiếu dữ liệu nếu có.", "customers, order_items", "Conditional aggregation hoặc self-join theo month_number, NULLIF", "12 dòng tháng với doanh thu hai năm và YoY"),
    (12, "Doanh thu và tăng trưởng", "Rất cao", "Trong năm 2025, tính doanh thu, số đơn, AOV và tỷ trọng doanh thu của từng cửa hàng trong tổng doanh thu. Tách riêng khách sỉ và khách không sỉ, đồng thời xếp hạng cửa hàng trong từng phân khúc.", "Phân khúc bằng is_ban_si; doanh thu chỉ Bán; tỷ trọng trong từng phân khúc.", "customers, order_items", "GROUP BY cửa hàng/phân khúc, window SUM và RANK", "Mỗi cửa hàng/phân khúc có KPI, tỷ trọng và thứ hạng"),
    (13, "Doanh thu và tăng trưởng", "Rất cao", "Phân tích doanh thu của từng thương hiệu theo quý trong năm 2025. Với mỗi thương hiệu và quý, trả doanh thu, tổng số lượng, số đơn, số khách, AOV, tỷ trọng doanh thu trong quý và tăng trưởng so với quý trước.", "Nhóm quý/thương hiệu; tỷ trọng trong quý; LAG theo thương hiệu.", "customers, order_items", "Quarter aggregate, window SUM, LAG PARTITION BY brand", "Mỗi quý/thương hiệu có KPI, tỷ trọng và QoQ"),
    (14, "Doanh thu và tăng trưởng", "Cao", "Với ba thương hiệu ĐÔNG HẢI, ZUCIA và ZUCIANI trong năm 2025, phân tích doanh thu theo từng nhóm kênh Offline, Online và Ecom. Cho biết nhóm kênh đóng góp lớn nhất cho mỗi thương hiệu và tỷ trọng tương ứng.", "Ba thương hiệu cố định; ba nhóm kênh; tìm kênh đứng đầu mỗi thương hiệu.", "customers, order_items", "Aggregate thương hiệu/kênh, window tỷ trọng, ROW_NUMBER", "Một dòng tổng hợp hoặc chi tiết xếp hạng kênh theo thương hiệu"),
    (15, "Sản phẩm và danh mục", "Cao", "Tìm top 10 danh mục sản phẩm có doanh thu cao nhất trong năm 2025, chỉ tính đơn Bán, loại dòng dịch vụ và quà tặng, không tính khách sỉ và khách không phân tích. Trả doanh thu, số lượng, số đơn, số khách và tỷ trọng doanh thu.", "Loại la_dich_vu, la_qua_tang, is_ban_si và khong_phan_tich; top 10 theo doanh thu.", "customers, order_items", "JOIN, aggregate, window tỷ trọng, ORDER BY/LIMIT", "Top 10 category với năm KPI"),
    (16, "Sản phẩm và danh mục", "Rất cao", "Phân tích sản phẩm thuộc danh mục cha TRE EM theo từng tháng năm 2025. Trả tổng số lượng, doanh thu, số khách, tỷ lệ khách quay lại mua trẻ em từ hai tháng trở lên và cửa hàng có doanh thu trẻ em cao nhất mỗi tháng.", "parent_category = TRE EM; xác định khách mua ở ít nhất hai tháng; top cửa hàng từng tháng.", "customers, order_items", "CTE monthly customers, COUNT DISTINCT month, ROW_NUMBER cửa hàng", "Mỗi tháng có KPI trẻ em, tỷ lệ quay lại và cửa hàng dẫn đầu"),
    (17, "Sản phẩm và danh mục", "Cao", "Với thương hiệu ZUCIA trong năm 2025, tìm 10 tổ hợp size và màu có số lượng bán cao nhất. Loại giá trị NULL, quà tặng, dịch vụ và đơn không phải Bán. Trả số lượng, doanh thu và tỷ trọng số lượng.", "brand ZUCIA; size/màu không NULL; loại quà tặng/dịch vụ; top theo qty.", "customers, order_items", "GROUP BY size/màu, window SUM, ORDER BY/LIMIT", "Top 10 tổ hợp size-màu"),
    (18, "Sản phẩm và danh mục", "Cao", "So sánh 20 nhà cung cấp có doanh thu cao nhất trong năm 2025 theo doanh thu, số lượng, số đơn, số danh mục, số thương hiệu và giá bán trung bình. Loại dòng không có nhà cung cấp.", "nha_cung_cap không NULL; đơn Bán; nhiều COUNT DISTINCT.", "customers, order_items", "Aggregate nhà cung cấp, ORDER BY/LIMIT", "Top 20 nhà cung cấp với sáu chỉ tiêu"),
    (19, "Khách hàng nâng cao", "Rất cao", "Tính RFM thô cho toàn bộ khách hàng từ ngày 01/01/2025 đến hết ngày 30/11/2026, ngày chốt là 30/11/2026. Recency là số ngày kể từ lần mua Bán gần nhất, Frequency là số đơn Bán phân biệt và Monetary là tổng thành tiền. Loại nhân viên, khách sỉ và khách không phân tích. Trả top 100 khách theo Monetary.", "R/F/M thô, không tự tạo điểm phân khúc; ngày chốt rõ ràng; loại ba nhóm khách.", "customers, order_items", "Aggregate theo khách, DATE_DIFF, ORDER BY/LIMIT", "Top 100 khách với Recency, Frequency, Monetary"),
    (20, "Khách hàng nâng cao", "Rất cao", "Tìm khách thuộc top 10% doanh thu nhưng không nằm trong top 10% số đơn trong năm 2025. Trả mã khách, tỉnh thành, số đơn, doanh thu, AOV, thứ hạng doanh thu và thứ hạng số đơn.", "Hai phân vị độc lập; chọn nhóm doanh thu cao nhưng số đơn không top 10%.", "customers, order_items", "Aggregate khách, NTILE hoặc PERCENT_RANK, window rank", "Khách thỏa chênh lệch phân vị doanh thu và tần suất"),
    (21, "Khách hàng nâng cao", "Rất cao", "Theo từng tháng năm 2025, tính số khách mua hàng, số khách đã từng mua trước tháng đó, số khách mua lần đầu và tỷ lệ khách quay lại. Đơn đầu tiên phải được xác định trên toàn bộ lịch sử trước khi lọc năm 2025.", "Tìm first purchase toàn lịch sử; phân loại mới/cũ theo từng tháng.", "customers, order_items", "CTE first_purchase, monthly cohort, conditional distinct counts", "12 dòng tháng với khách tổng, mới, quay lại và tỷ lệ"),
    (22, "Khách hàng nâng cao", "Rất cao", "Tạo cohort khách hàng theo tháng phát sinh đơn Bán hợp lệ đầu tiên trong năm 2025. Với mỗi cohort, tính số khách quay lại mua ở tháng 0, tháng 1, tháng 2 và tháng 3, cùng tỷ lệ giữ chân tương ứng.", "Cohort theo tháng đơn đầu tiên; month offset 0–3; mẫu số là quy mô cohort.", "customers, order_items", "First purchase, DATE_DIFF month, cohort matrix, conditional aggregation", "Một dòng mỗi cohort với số khách và retention M0–M3"),
    (23, "Đổi trả và nghiệp vụ", "Cao", "Theo từng tháng năm 2025, tính số đơn Bán, số đơn Đổi, số đơn Trả, số đơn Trả đặt và tỷ lệ tổng đơn đổi trả trên số đơn Bán. Trả thêm chênh lệch tỷ lệ so với tháng trước.", "Đếm DISTINCT ma_don theo loai_don; tỷ lệ đổi trả; LAG tỷ lệ.", "customers, order_items", "Conditional COUNT DISTINCT, monthly aggregate, LAG", "Mỗi tháng có số đơn theo loại và tỷ lệ"),
    (24, "Đổi trả và nghiệp vụ", "Rất cao", "Tìm 10 cửa hàng có tỷ lệ đơn Đổi trên đơn Bán cao nhất năm 2025, nhưng chỉ xét cửa hàng có ít nhất 1.000 đơn Bán. Trả số đơn Bán, số đơn Đổi, tỷ lệ đổi và doanh thu bán.", "Ngưỡng tối thiểu 1.000 đơn Bán; tỷ lệ Đổi/Bán; top 10.", "customers, order_items", "Aggregate cửa hàng, HAVING, NULLIF, ORDER BY/LIMIT", "Top 10 cửa hàng đủ ngưỡng theo tỷ lệ đổi"),
    (25, "Đổi trả và nghiệp vụ", "Rất cao", "Phân tích các đơn Đổi trong năm 2025 có mã đơn gốc. Tính số đơn đổi, số đơn gốc duy nhất, tổng giá trị dòng đổi và tỷ lệ đơn đổi có thể liên kết được với một đơn Bán trong dữ liệu.", "Dùng ma_don_goc; so khớp với ma_don của đơn Bán; tránh nhân dòng khi join.", "order_items", "Order-grain CTE cho đơn đổi và đơn gốc, LEFT JOIN", "Các KPI liên kết đơn đổi với đơn gốc"),
    (26, "Bán sỉ và bán lẻ", "Cao", "So sánh khách sỉ và khách không sỉ theo từng tháng năm 2025 về doanh thu, số đơn, số khách, số lượng sản phẩm và AOV. Tính tỷ trọng doanh thu của mỗi phân khúc trong từng tháng.", "Phân khúc bằng is_ban_si TRUE/FALSE; NULL không tự xếp bán lẻ.", "customers, order_items", "Monthly segment aggregate, window tỷ trọng", "Mỗi tháng/phân khúc có KPI và tỷ trọng"),
    (27, "Bán sỉ và bán lẻ", "Cao", "Tìm top 10 cửa hàng có doanh thu khách sỉ cao nhất năm 2025. Trả doanh thu sỉ, số khách sỉ, số đơn sỉ, AOV sỉ và tỷ trọng doanh thu sỉ trong tổng doanh thu của cửa hàng.", "Tử số doanh thu is_ban_si TRUE; mẫu số là toàn bộ doanh thu Bán của cửa hàng.", "customers, order_items", "Conditional aggregation cửa hàng, NULLIF, ORDER BY/LIMIT", "Top 10 cửa hàng theo doanh thu sỉ và tỷ trọng"),
    (28, "Nhân viên và điểm", "Rất cao", "Phân tích hiệu suất nhân viên bán hàng theo từng quý năm 2025. Trả số đơn, doanh thu, AOV, tổng điểm, số đơn có điểm và điểm trung bình trên mỗi đơn có điểm. Xếp hạng nhân viên theo doanh thu trong từng quý.", "Đếm đơn DISTINCT; điểm tổng hợp theo dòng nhưng đơn có điểm cần tổng hợp ở grain đơn.", "customers, order_items", "Order-grain CTE, quarterly aggregate, RANK theo quý", "Mỗi quý/nhân viên có KPI điểm và thứ hạng"),
    (29, "Nhân viên và điểm", "Cao", "So sánh chương trình điểm giữa Offline, Online và Ecom trong năm 2025. Trả tổng số đơn Bán, số đơn có điểm, tỷ lệ đơn có điểm, tổng điểm và điểm trung bình trên đơn có điểm.", "Ba kênh; đơn có điểm khi tổng point của đơn lớn hơn 0.", "customers, order_items", "Order-grain aggregate rồi GROUP BY kenh", "Ba dòng kênh với các KPI chương trình điểm"),
    (30, "Chất lượng dữ liệu", "Rất cao", "Kiểm tra chất lượng dữ liệu hiện tại: số dòng trùng line_id, số đơn có nhiều order_source hoặc nhiều kênh khác nhau, số khách có cả is_ban_si TRUE và FALSE, số order_items không tìm thấy khách hàng, số đơn có nhiều nhân viên bán hàng và số dòng có thành tiền khác qty nhân giá bán.", "Kiểm tra uniqueness, consistency theo đơn/khách, orphan FK và công thức tiền.", "customers, order_items", "Nhiều CTE kiểm tra độc lập, UNION ALL kết quả", "Một bảng tên kiểm tra, số lỗi và mô tả"),
]


GROUP_DESCRIPTIONS = {
    "Campaign khách hàng": "Lọc tập khách theo nhiều điều kiện chọn và loại trừ.",
    "TMĐT và kênh bán": "Cohort, hành vi đa kênh và so sánh sàn.",
    "Doanh thu và tăng trưởng": "Tỷ trọng, xếp hạng, tăng trưởng tháng/quý/năm.",
    "Sản phẩm và danh mục": "Phân tích thương hiệu, danh mục, size, màu và nhà cung cấp.",
    "Khách hàng nâng cao": "RFM, khách mới/cũ, phân vị và retention cohort.",
    "Đổi trả và nghiệp vụ": "Tỷ lệ đổi trả và liên kết đơn gốc.",
    "Bán sỉ và bán lẻ": "So sánh phân khúc bằng cờ is_ban_si.",
    "Nhân viên và điểm": "Hiệu suất nhân viên và chương trình tích điểm.",
    "Chất lượng dữ liệu": "Kiểm tra khóa, quan hệ, nhất quán và công thức.",
}


def build_workbook() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    summary = workbook.active
    summary.title = "Tổng quan"
    cases_sheet = workbook.create_sheet("Test cases")

    for sheet in (summary, cases_sheet):
        sheet.sheet_view.showGridLines = False

    summary["A2"] = "Bộ kiểm thử Analytics Agent"
    summary["A2"].font = Font(name="Arial", size=16, bold=True, color=DARK)
    summary["A3"] = "30 câu hỏi phức tạp dùng để kiểm tra lọc dữ liệu, KPI, CTE, window function và cohort."
    summary["A3"].font = Font(name="Arial", size=10, italic=True, color="667085")
    summary["A4"] = "Cập nhật: 02/12/2026 | Nguồn nghiệp vụ: Semantic Catalog của dự án"
    summary["A4"].font = Font(name="Arial", size=9, color="667085")

    summary["A6"] = "Nhóm nghiệp vụ"
    summary["B6"] = "Số case"
    summary["C6"] = "Phạm vi kiểm tra"
    group_counts = {}
    for case in CASES:
        group_counts[case[1]] = group_counts.get(case[1], 0) + 1
    for row_index, (group, description) in enumerate(GROUP_DESCRIPTIONS.items(), 7):
        summary.cell(row_index, 1, group)
        summary.cell(row_index, 2, group_counts[group])
        summary.cell(row_index, 3, description)

    summary["E6"] = "Hướng dẫn sử dụng"
    instructions = [
        "1. Sao chép câu hỏi trong sheet Test cases vào giao diện Agent.",
        "2. Đối chiếu bảng/cột, bộ lọc và kỹ thuật SQL kỳ vọng.",
        "3. Cập nhật Trạng thái test và ghi kết quả thực tế.",
        "4. Ưu tiên case 4, 5, 10, 19, 22 và 30 để kiểm tra toàn diện.",
    ]
    for offset, text in enumerate(instructions, 7):
        summary.cell(offset, 5, text)
    summary["E12"] = "Mở danh sách đầy đủ"
    summary["E12"].hyperlink = "#'Test cases'!A1"
    summary["E12"].style = "Hyperlink"

    summary_header = summary["A6:C6"]
    for row in summary_header:
        for cell in row:
            cell.fill = PatternFill("solid", fgColor=NAVY)
            cell.font = Font(name="Arial", size=10, bold=True, color=WHITE)
            cell.alignment = Alignment(horizontal="center", vertical="center")
    summary["E6"].fill = PatternFill("solid", fgColor=PURPLE)
    summary["E6"].font = Font(name="Arial", size=10, bold=True, color=WHITE)
    summary["E6"].alignment = Alignment(horizontal="center")
    for row in summary.iter_rows(min_row=7, max_row=15, min_col=1, max_col=3):
        for cell in row:
            cell.font = Font(name="Arial", size=10, color=DARK)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            cell.border = Border(bottom=THIN_GRAY)
    for row in summary.iter_rows(min_row=7, max_row=10, min_col=5, max_col=5):
        row[0].font = Font(name="Arial", size=10, color=DARK)
        row[0].alignment = Alignment(wrap_text=True, vertical="top")
    summary.column_dimensions["A"].width = 28
    summary.column_dimensions["B"].width = 12
    summary.column_dimensions["C"].width = 54
    summary.column_dimensions["D"].width = 4
    summary.column_dimensions["E"].width = 72
    summary.freeze_panes = "A6"
    summary.auto_filter.ref = "A6:C15"

    cases_sheet["A2"] = "Danh sách câu hỏi kiểm thử phức tạp"
    cases_sheet["A2"].font = Font(name="Arial", size=16, bold=True, color=DARK)
    cases_sheet["A3"] = "Cập nhật trạng thái sau mỗi lần chạy để theo dõi chất lượng Agent."
    cases_sheet["A3"].font = Font(name="Arial", size=10, italic=True, color="667085")
    headers = [
        "Case ID", "Nhóm nghiệp vụ", "Độ khó", "Câu hỏi kiểm thử",
        "Logic/bộ lọc cần kiểm tra", "Bảng sử dụng", "Kỹ thuật SQL kỳ vọng",
        "Kết quả mong đợi", "Trạng thái test", "Ghi chú kết quả thực tế",
    ]
    for col, header in enumerate(headers, 1):
        cases_sheet.cell(5, col, header)

    for row_index, case in enumerate(CASES, 6):
        case_id, group, difficulty, question, logic, tables, technique, expected = case
        values = [
            f"CASE-{case_id:02d}", group, difficulty, question, logic,
            tables, technique, expected, "Chưa chạy", "",
        ]
        for col, value in enumerate(values, 1):
            cases_sheet.cell(row_index, col, value)

    header_range = cases_sheet["A5:J5"]
    for row in header_range:
        for cell in row:
            cell.fill = PatternFill("solid", fgColor=NAVY)
            cell.font = Font(name="Arial", size=10, bold=True, color=WHITE)
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = Border(right=Side(style="thin", color=WHITE))

    for row_index in range(6, 36):
        fill = PatternFill("solid", fgColor=WHITE if row_index % 2 == 0 else LIGHT_GRAY)
        for col in range(1, 11):
            cell = cases_sheet.cell(row_index, col)
            cell.fill = fill
            cell.font = Font(name="Arial", size=10, color=DARK)
            cell.alignment = Alignment(
                horizontal="center" if col in (1, 3, 9) else "left",
                vertical="top",
                wrap_text=True,
            )
            cell.border = Border(bottom=THIN_GRAY)
        cases_sheet.row_dimensions[row_index].height = 96

    widths = {
        "A": 12, "B": 26, "C": 12, "D": 78, "E": 62,
        "F": 24, "G": 48, "H": 48, "I": 18, "J": 42,
    }
    for column, width in widths.items():
        cases_sheet.column_dimensions[column].width = width
    cases_sheet.row_dimensions[5].height = 34
    cases_sheet.freeze_panes = "D6"
    cases_sheet.auto_filter.ref = "A5:J35"

    validation = DataValidation(
        type="list",
        formula1='"Chưa chạy,Đạt,Không đạt,Cần xem lại"',
        allow_blank=False,
    )
    cases_sheet.add_data_validation(validation)
    validation.add("I6:I35")

    cases_sheet.conditional_formatting.add(
        "I6:I35",
        FormulaRule(formula=['$I6="Đạt"'], fill=PatternFill("solid", fgColor=GREEN)),
    )
    cases_sheet.conditional_formatting.add(
        "I6:I35",
        FormulaRule(formula=['$I6="Không đạt"'], fill=PatternFill("solid", fgColor=RED)),
    )
    cases_sheet.conditional_formatting.add(
        "I6:I35",
        FormulaRule(formula=['$I6="Cần xem lại"'], fill=PatternFill("solid", fgColor=AMBER)),
    )

    table = Table(displayName="AgentComplexTestCases", ref="A5:J35")
    table.tableStyleInfo = TableStyleInfo(
        name="TableStyleMedium2",
        showFirstColumn=False,
        showLastColumn=False,
        showRowStripes=True,
        showColumnStripes=False,
    )
    cases_sheet.add_table(table)

    summary.sheet_properties.tabColor = NAVY
    cases_sheet.sheet_properties.tabColor = PURPLE
    workbook.calculation.fullCalcOnLoad = True
    workbook.calculation.forceFullCalc = True
    workbook.save(OUTPUT_PATH)

    # Kiểm tra lại file đã lưu bằng một lần mở độc lập.
    checked = load_workbook(OUTPUT_PATH, data_only=False)
    assert checked.sheetnames == ["Tổng quan", "Test cases"]
    assert checked["Test cases"].max_row == 35
    assert checked["Test cases"]["A6"].value == "CASE-01"
    assert checked["Test cases"]["A35"].value == "CASE-30"
    assert checked["Test cases"].tables["AgentComplexTestCases"].ref == "A5:J35"
    checked.close()
    print(OUTPUT_PATH)


if __name__ == "__main__":
    build_workbook()
