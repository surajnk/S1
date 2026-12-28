odoo.define('mrp_profit_report.Dashboard', function (require) {
'use strict';

var AbstractAction = require('web.AbstractAction');
var core = require('web.core');
var QWeb = core.qweb;
var _t = core._t;

var ROWS = 8;

/** Smallest "round" step so that 4 steps cover the value. */
function niceStep(value) {
    var raw = (value || 1) / 4;
    var pow = Math.pow(10, Math.floor(Math.log(raw) / Math.LN10));
    return _.find([1, 2, 2.5, 5, 10], function (m) { return m * pow >= raw; }) * pow;
}

var ProfitDashboard = AbstractAction.extend({
    events: {
        'click .o_mpl_period': '_onPeriod',
        'click .o_mpl_tab': '_onTab',
        'click .o_mpl_refresh': '_onRefresh',
        'click .o_mpl_open': '_onOpenList',
        'click .o_mpl_row': '_onOpenOrder',
        'click .o_mpl_rank_row': '_onOpenGroup',
        'click .o_mpl_goto': '_onGoto',
        'keydown .o_mpl_row, .o_mpl_rank_row': '_onRowKey',
        'mousemove [data-tip]': '_onTip',
        'mouseleave [data-tip]': '_onTipHide',
        'focusin [data-tip]': '_onTip',
        'focusout [data-tip]': '_onTipHide',
    },

    init: function () {
        this._super.apply(this, arguments);
        this.period = 'year';
        this.tab = 'best';
    },
    willStart: function () {
        return Promise.all([this._super.apply(this, arguments), this._fetch()]);
    },
    start: function () {
        var self = this;
        return this._super.apply(this, arguments).then(function () {
            // Actions are rendered from Odoo's 'Action' template, which ignores className
            self.$el.addClass('o_mpl');
            self._render();
        });
    },

    // ---------------------------------------------------------------- data

    _fetch: function () {
        var self = this;
        return this._rpc({
            model: 'mrp.profit.report',
            method: 'get_dashboard_data',
            args: [this.period],
        }).then(function (data) {
            self.data = data;
        });
    },
    _reload: function () {
        var self = this;
        this.$el.addClass('o_mpl_loading');
        return this._fetch().then(function () {
            self._render();
        }).guardedCatch(function () {
            self.$el.removeClass('o_mpl_loading');
        });
    },

    // ---------------------------------------------------------- formatting

    _money: function (value, compact) {
        var abs = Math.abs(value);
        var text;
        if (compact && abs >= 1e6) {
            text = (abs / 1e6).toFixed(2) + 'M';
        } else if (compact && abs >= 1e4) {
            text = (abs / 1e3).toFixed(1) + 'K';
        } else {
            text = Math.round(abs).toLocaleString('en-US');
        }
        var cur = this.data.currency;
        text = cur.position === 'before' ? cur.symbol + text : text + ' ' + cur.symbol;
        return (Math.round(value) < 0 ? '\u2212' : '') + text;
    },
    _axis: function (value) {
        var cur = this.data.currency.symbol;
        return cur + (value >= 1e6 ? value / 1e6 + 'M' : value >= 1e3 ? value / 1e3 + 'K' : value);
    },
    _percent: function (value) {
        return (value < 0 ? '\u2212' : '') + Math.abs(value).toFixed(1) + '%';
    },

    // ----------------------------------------------------------- rendering

    /** Parts of the ring: of each 100 sold, or of the cost when nothing was earned. */
    _split: function () {
        var self = this;
        var t = this.data.totals;
        var earned = t.profit >= 0 && t.revenue > 0;
        var whole = earned ? t.revenue : t.total_cost;
        var parts = [
            ['material', _t('Material'), t.material_cost, '#f47230'],
            ['labour', _t('Labour'), t.labour_cost, '#6a55c8'],
            ['overhead', _t('Overhead'), t.overhead_cost, '#e0a100'],
        ];
        if (earned) {
            parts.push(['profit', _t('Profit you keep'), t.profit, '#12966a']);
        }
        var stops = [];
        var at = 0;
        var rows = _.map(parts, function (part) {
            var share = whole > 0 ? Math.max(0, part[2] / whole * 100) : 0;
            if (share) {
                var end = at + share;
                var gap = Math.min(0.6, share / 3);
                stops.push(part[3] + ' ' + at + '% ' + (end - gap) + '%', '#fff ' + (end - gap) + '% ' + end + '%');
                at = end;
            }
            return {key: part[0], label: part[1], color: part[3],
                    amount: self._money(part[2]), share: self._percent(share)};
        });
        return {
            earned: earned,
            rows: rows,
            ring: stops.length ? 'conic-gradient(' + stops.join(', ') + ')' : '#e4e9ed',
            center: earned ? Math.round(t.margin) + '%' : self._money(t.total_cost, true),
            caption: earned ? _t('profit') : _t('total cost'),
        };
    },
    _monthChart: function () {
        var self = this;
        var max = _.max(_.map(this.data.months, function (m) {
            return Math.max(m.revenue, m.total_cost);
        }).concat([1]));
        var step = niceStep(max);
        var top = Math.ceil(max / step) * step;
        return {
            ticks: _.map(_.range(0, top + step / 2, step), function (v) {
                return {label: self._axis(v), pos: v / top * 100};
            }),
            columns: _.map(this.data.months, function (m) {
                return {
                    label: m.label,
                    revenue: Math.max(0, m.revenue / top * 100),
                    cost: Math.max(0, m.total_cost / top * 100),
                    tip: [m.label,
                        _t('Revenue') + ': ' + self._money(m.revenue),
                        _t('Cost') + ': ' + self._money(m.total_cost),
                        _t('Profit') + ': ' + self._money(m.profit)].join('\n'),
                };
            }),
        };
    },
    _ranking: function (rows) {
        var self = this;
        var max = _.max(_.map(rows, function (r) { return Math.abs(r.profit); }).concat([1]));
        var hasLoss = _.some(rows, function (r) { return r.profit < 0; });
        return {
            hasLoss: hasLoss,
            rows: _.map(rows, function (r) {
                return {
                    id: r.id, label: r.label, orders: r.orders, amount: self._money(r.profit), loss: r.profit < 0,
                    width: Math.abs(r.profit) / max * 100,
                    tip: [r.label,
                        _t('Revenue') + ': ' + self._money(r.revenue),
                        _t('Profit') + ': ' + self._money(r.profit),
                        _t('Orders') + ': ' + r.orders].join('\n'),
                };
            }),
        };
    },
    _tableRows: function () {
        var self = this;
        var tab = this.tab;
        var orders = _.filter(this.data.orders, function (o) {
            if (tab === 'no_sale') { return o.status === 'no_sale'; }
            if (o.status === 'no_sale') { return false; }
            if (tab === 'loss') { return o.profit < 0; }
            if (tab === 'best') { return o.profit >= 0; }
            return o.status !== 'ok';
        });
        orders = _.sortBy(orders, function (o) {
            return tab === 'best' ? -o.profit : tab === 'no_sale' ? -o.total_cost : o.profit;
        });
        return {
            total: orders.length,
            rows: _.map(orders.slice(0, ROWS), function (o) {
                var sold = o.status !== 'no_sale';
                return _.extend({}, o, {
                    loss: sold && o.profit < 0,
                    date_text: moment(o.date).format('D MMM YYYY'),
                    quantity_text: Math.round(o.quantity).toLocaleString('en-US'),
                    revenue_text: sold ? self._money(o.revenue) : '\u2013',
                    cost_text: self._money(o.total_cost),
                    profit_text: sold ? self._money(o.profit) : '\u2013',
                    margin_text: sold && o.revenue ? self._percent(o.margin) : '\u2013',
                });
            }),
        };
    },
    _render: function () {
        this.$el.removeClass('o_mpl_loading');
        if (!this.data.access) {
            this.$el.html(QWeb.render('mrp_profit_report.NoAccess', {}));
            return;
        }
        var t = this.data.totals;
        this.$el.html(QWeb.render('mrp_profit_report.Dashboard', {
            period: this.period,
            periods: [['month', _t('This month')], ['quarter', _t('This quarter')],
                      ['year', _t('This year')], ['all', _t('All time')]],
            counts: this.data.counts,
            loss: t.profit < 0,
            hero: this._money(Math.abs(t.profit)),
            margin: this._percent(t.margin),
            revenue: this._money(t.revenue),
            // Rounded so that sales - cost = profit on screen
            cost: this._money(Math.round(t.revenue) - Math.round(t.profit)),
            chart: this._monthChart(),
            split: this._split(),
            kept: this._money(Math.abs(t.margin)),
            hundred: this._money(100),
            average: this._money(t.profit / (this.data.counts.orders || 1)),
            products: this._ranking(this.data.products),
            customers: this._ranking(this.data.customers),
        }));
        this._renderTable();
    },
    _renderTable: function () {
        var counts = this.data.counts;
        this.$('.o_mpl_orders').html(QWeb.render('mrp_profit_report.Orders', {
            tab: this.tab,
            tabs: [['best', _t('Most profitable'), counts.profitable], ['loss', _t('Lost money'), counts.loss],
                   ['review', _t('Check costs'), counts.review], ['no_sale', _t('No sales order'), counts.no_sale]],
            table: this._tableRows(),
        }));
    },

    // ------------------------------------------------------------ handlers

    _onPeriod: function (ev) {
        this.period = $(ev.currentTarget).data('period');
        this._reload();
    },
    _onTab: function (ev) {
        this.tab = $(ev.currentTarget).data('tab');
        this._renderTable();
    },
    _onGoto: function (ev) {
        this.tab = $(ev.currentTarget).data('tab');
        this._renderTable();
        this.$('.o_mpl_orders')[0].scrollIntoView({behavior: 'smooth', block: 'start'});
    },
    _onRefresh: function () {
        this._reload();
    },
    _openList: function (name, domain, filter) {
        var context = {};
        context['search_default_' + filter] = 1;
        this.do_action({
            type: 'ir.actions.act_window',
            name: name,
            res_model: 'mrp.profit.report',
            views: [[false, 'list'], [false, 'pivot'], [false, 'graph']],
            domain: this.data.domain.concat(domain),
            context: context,
            target: 'current',
        });
    },
    _onOpenList: function (ev) {
        this._openList(_t('Profit & Loss by Order'), [], $(ev.currentTarget).data('filter'));
    },
    _onOpenGroup: function (ev) {
        var $row = $(ev.currentTarget);
        var field = $row.closest('[data-field]').data('field');
        this._openList($row.find('.o_mpl_rank_label').text(), [[field, '=', $row.data('id') || false]], 'sold');
    },
    _onOpenOrder: function (ev) {
        this.do_action({
            type: 'ir.actions.act_window',
            res_model: 'mrp.production',
            res_id: $(ev.currentTarget).data('id'),
            views: [[false, 'form']],
            target: 'current',
        });
    },
    _onRowKey: function (ev) {
        if (ev.which === 13) {
            $(ev.currentTarget).click();
        }
    },
    _onTip: function (ev) {
        var target = ev.currentTarget;
        var lines = target.getAttribute('data-tip').split('\n');
        var $tip = this.$('.o_mpl_tip').empty();
        _.each(lines, function (line, i) {
            $('<div/>').text(line).toggleClass('o_mpl_tip_title', i === 0).appendTo($tip);
        });
        var box = target.getBoundingClientRect();
        var x = ev.type === 'mousemove' ? ev.clientX : box.left + box.width / 2;
        var y = ev.type === 'mousemove' ? ev.clientY : box.top + 20;
        $tip.addClass('show');
        var width = $tip.outerWidth();
        $tip.css({
            left: x + width + 28 > window.innerWidth ? x - width - 14 : x + 14,
            top: Math.max(8, y - $tip.outerHeight() - 10),
        });
    },
    _onTipHide: function () {
        this.$('.o_mpl_tip').removeClass('show');
    },
});

core.action_registry.add('mrp_profit_dashboard', ProfitDashboard);

return ProfitDashboard;
});
