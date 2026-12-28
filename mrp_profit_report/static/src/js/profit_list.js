odoo.define('mrp_profit_report.ProfitList', function (require) {
'use strict';

var ListController = require('web.ListController');
var ListView = require('web.ListView');
var viewRegistry = require('web.view_registry');

/** A row of the report stands for a manufacturing order: open that order. */
var ProfitListController = ListController.extend({
    _onOpenRecord: function (ev) {
        ev.stopPropagation();
        this.do_action({
            type: 'ir.actions.act_window',
            res_model: 'mrp.production',
            // the report uses the id of the manufacturing order
            res_id: this.model.get(ev.data.id, {raw: true}).res_id,
            views: [[false, 'form']],
            target: 'current',
        });
    },
});

var ProfitListView = ListView.extend({
    config: _.extend({}, ListView.prototype.config, {
        Controller: ProfitListController,
    }),
});

viewRegistry.add('mrp_profit_list', ProfitListView);

return ProfitListView;
});
