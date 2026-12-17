odoo.define('ef_stock.ListControllerSaveGuard', function (require) {
"use strict";

/**
 * Odoo 14 bug: a row save can be queued in the controller mutex while the row
 * it targets is removed from the list (e.g. the stock.quant "singleton" list
 * merges a new line into an existing quant and reloads, or the new line is
 * discarded). When the queued save finally runs, model.get() returns null and
 * ListController._saveRecord crashes with
 * "Cannot read properties of null (reading 'isDirty')".
 *
 * If the record no longer exists there is nothing to save: reject quietly
 * (same as BasicController does when a record cannot be saved) instead of
 * raising a traceback.
 */
var ListController = require('web.ListController');

ListController.include({
    _saveRecord: function (recordId) {
        // BasicController falls back to the view's main record when no id is
        // given, but ListController reads the record before that fallback and
        // crashes on an undefined id: apply the same fallback first.
        var args = Array.prototype.slice.call(arguments);
        args[0] = recordId || this.handle;
        if (!args[0] || !this.model.get(args[0], { raw: true })) {
            return Promise.reject("SaveRecord: record no longer exists");
        }
        return this._super.apply(this, args);
    },
});

});
