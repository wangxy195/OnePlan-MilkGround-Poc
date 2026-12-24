"""生成 DEV-04 标准客户回填模板（空白与脱敏合成样例）到 docs/dev04/templates/。不读取任何客户资料。"""
from pathlib import Path
from django.conf import settings
from django.core.management.base import BaseCommand
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

SHEETS = {
 'A01_需求扩展': ['场景编码','需求版本编码','粒度','周期开始','周期结束','拆分规则编码','需求性质','订单已含预测','调整类型','优先级','交期时间','SKU','节点','数量','单位','数据性质'],
 'A03_产能扩展': ['场景编码','工厂','产线','SKU','具备资格','产能换算值','产能单位','班次有效小时','生效日','失效日','最小起做量','连续生产小时','数据性质'],
 'A04_日历冻结扩展': ['场景编码','工厂','产线','SKU','计划日期','班次','开始','结束','日历类型','计划停机分钟','冻结数量','冻结放行时间','来源单据号','单据行','批次','供给节点','数据性质'],
 'A05_物料批次扩展': ['场景编码','工厂','节点','物料编码','物料名称','数量','单位','单据号','单据行','批次号','可用时间','数据性质'],
 'A06_半成品与分装': ['场景编码','半成品编码','名称','单位','最小起做量','最大组批量','连续小时','收率','产出速率','生产产线','SKU','单箱用量','拆分比例','比例可调','下限','上限','启用组批','数据性质'],
 'A07_场景覆盖与放行': ['场景编码','覆盖类型','目标键','参数值','单位','确认状态','说明','数据性质'],
 'B01_战区目标扩展': ['场景编码','需求版本编码','战区','目标节点','SKU','需求日期','交期时间','需求数量','阶段','优先级','目标数量','单位','数据性质'],
 'B02_批次扩展': ['场景编码','节点','SKU','批次号','生产日期','有效期至','账面量','预占量','冻结量','放行状态','预计放行','实际放行','数据截点','温区','数据性质'],
 'B03_单据扩展': ['场景编码','记录类型','单据号','单据行','战区','来源节点','目标节点','SKU','批次号','数量','发运时间','预计到达','实际到达','业务状态','已计入现货','冲减目标','数据截点','温区','数据性质'],
 'B04_路线车次扩展': ['场景编码','路线编码','路线名称','路线类型','分段号','起点','终点','运输小时','中转处理小时','温区','车辆编码','车次编码','发车','到达','第一段到达','第二段发车','中转处理小时','载重上限kg','容积上限m3','已占载重kg','已占容积m3','发车时窗起','发车时窗止','收货时窗起','收货时窗止','车辆启用','车次启用','车次状态','数据截点','数据性质'],
 'B05_SKU运输属性': ['SKU编码','整箱毛重kg','整箱体积m3','到仓剩余保质期天数','数据性质'],
 'B06_场景车辆覆盖': ['场景编码','车辆编码','场景启用','场景载重上限kg','场景容积上限m3','说明'],
}
SAMPLE = {
 'A01_需求扩展': ['SAMPLE-SCN','DV-SAMPLE-1','月','2026-12-01','2026-12-31','SP-MONTH','预测','否','正常','100','','SKU-125-A','N-ZA','630','BOX','合成数据'],
 'A03_产能扩展': ['SAMPLE-SCN','F01','L01','SKU-125-A','是','200','KG','8','2026-12-01','2027-01-31','50','0.5','演示假设'],
 'A05_物料批次扩展': ['SAMPLE-SCN','F01','N-WH01','MAT-SAMPLE','合成包材','150','SET','PO-SAMPLE','1','B1','2026-12-01 08:00','合成数据'],
 'A06_半成品与分装': ['SAMPLE-SCN','SF-SAMPLE','合成半成品','KG','200','500','0.5','0.95','400','L03','SKU-125-A','2.0','0.6','是','0.5','0.7','是','演示假设'],
 'B01_战区目标扩展': ['SAMPLE-SCN','DV-SAMPLE-1','Z-A','N-ZA','SKU-125-A','2026-12-10','2026-12-10 18:00','140','常规','10','140','BOX','合成数据'],
 'B02_批次扩展': ['SAMPLE-SCN','N-WH02','SKU-125-A','BATCH-SAMPLE','2026-12-05','2026-12-25','150','20','0','已放行','','2026-12-08 08:00','2026-12-07 00:00','冷藏','合成数据'],
 'B05_SKU运输属性': ['SKU-125-A','2.5','0.02','7','演示假设'],
}
def write_wb(path, sample=False):
    wb=Workbook(); wb.remove(wb.active)
    for title, headers in SHEETS.items():
        ws=wb.create_sheet(title[:31]); ws.append(headers)
        for i in range(1,len(headers)+1):
            c=ws.cell(row=1,column=i); c.font=Font(bold=True,color='FFFFFF'); c.fill=PatternFill('solid',fgColor='163650')
        if sample and title in SAMPLE: ws.append(SAMPLE[title])
        ws.freeze_panes='A2'
    guide=wb.create_sheet('字段说明与填写要求')
    guide.append(['说明','本模板为DEV-04标准扩展导入结构（合成结构，非客户原始模板字段映射）；正式映射见 docs/dev04/02_CUSTOMER_DATA_MAPPING.md'])
    guide.append(['数据性质','仅合成数据/演示假设；不得将合成数据标记为真实客户数据或已确认规则'])
    wb.save(path)
class Command(BaseCommand):
    help='Generate DEV-04 blank and synthetic sample workbooks under docs/dev04/templates/'
    def handle(self,*args,**opts):
        out=Path(settings.BASE_DIR)/'docs/dev04/templates'; out.mkdir(parents=True,exist_ok=True)
        write_wb(out/'DEV04_标准客户回填模板_空白.xlsx',False)
        write_wb(out/'DEV04_脱敏合成样例模板.xlsx',True)
        self.stdout.write(self.style.SUCCESS('DEV-04 templates generated in docs/dev04/templates (blank + synthetic sample).'))
