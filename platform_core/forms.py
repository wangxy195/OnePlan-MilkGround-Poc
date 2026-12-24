from django import forms
from .models import (Uom, ProductFamily, SKU, SemiFinished, Factory, ProductionLine,
                     Warehouse, Zone, SupplyNode, SupplyRelation, SkuSemiRelation, BusinessRule)


class StyledForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            widget = field.widget
            if isinstance(widget, forms.CheckboxInput):
                widget.attrs.setdefault('class', 'checkbox')
            else:
                widget.attrs.setdefault('class', 'form-control')
            if isinstance(widget, forms.DateInput):
                widget.input_type = 'date'
            if isinstance(widget, forms.DateTimeInput):
                widget.input_type = 'datetime-local'


class UomForm(StyledForm):
    class Meta:
        model = Uom
        fields = ['code', 'name', 'dimension', 'is_base', 'base_uom', 'factor', 'note']

    def clean(self):
        d = super().clean()
        if d.get('is_base') and d.get('base_uom'):
            self.add_error('base_uom', '基本单位不能同时指定基准单位。')
        if d.get('base_uom') and d.get('base_uom') == self.instance:
            self.add_error('base_uom', '基准单位不能是自身。')
        if not d.get('is_base') and not d.get('base_uom'):
            self.add_error('base_uom', '非基本单位必须指定基准单位与换算系数。')
        if not d.get('is_base') and d.get('factor') is not None and d.get('factor') <= 0:
            self.add_error('factor', '换算系数必须大于 0。')
        return d


class ProductFamilyForm(StyledForm):
    class Meta:
        model = ProductFamily
        fields = ['code', 'name', 'description']


class SKUForm(StyledForm):
    class Meta:
        model = SKU
        fields = ['code', 'name', 'product_family', 'spec', 'net_weight_g', 'base_uom',
                  'shelf_life_days', 'temp_zone', 'active', 'data_nature', 'source']


class SemiFinishedForm(StyledForm):
    class Meta:
        model = SemiFinished
        fields = ['code', 'name', 'spec', 'uom', 'shelf_life_days', 'min_batch_qty', 'max_batch_qty',
                  'continuous_hours', 'yield_rate', 'production_rate', 'production_line', 'data_nature', 'source']


class FactoryForm(StyledForm):
    class Meta:
        model = Factory
        fields = ['code', 'name', 'region', 'active', 'data_nature']


class ProductionLineForm(StyledForm):
    class Meta:
        model = ProductionLine
        fields = ['code', 'factory', 'name', 'line_type', 'rated_boxes_per_hour',
                  'shift_hours', 'temp_zone', 'active', 'data_nature']


class WarehouseForm(StyledForm):
    class Meta:
        model = Warehouse
        fields = ['code', 'name', 'factory', 'node_type', 'temp_zones', 'active', 'data_nature']


class ZoneForm(StyledForm):
    class Meta:
        model = Zone
        fields = ['code', 'name', 'region', 'active', 'data_nature']


class SupplyNodeForm(StyledForm):
    class Meta:
        model = SupplyNode
        fields = ['code', 'name', 'node_type', 'factory', 'warehouse', 'zone', 'active', 'data_nature']


class SupplyRelationForm(StyledForm):
    class Meta:
        model = SupplyRelation
        fields = ['source', 'target', 'supply_type', 'priority', 'lead_time_hours', 'enabled', 'data_nature']

    def clean(self):
        d = super().clean()
        if d.get('source') and d.get('target') and d.get('source') == d.get('target'):
            self.add_error('target', '供给节点与需求节点不能相同。')
        return d


class SkuSemiRelationForm(StyledForm):
    class Meta:
        model = SkuSemiRelation
        fields = ['sku', 'semi_finished', 'qty_per_unit', 'uom', 'split_ratio', 'ratio_adjustable',
                  'min_ratio', 'max_ratio', 'batch_planning_enabled', 'data_nature']


class BusinessRuleForm(StyledForm):
    class Meta:
        model = BusinessRule
        fields = ['code', 'name', 'domain', 'scope', 'param_value', 'unit', 'priority',
                  'constraint_type', 'enabled', 'rule_version', 'source', 'confirmation_status', 'description']
