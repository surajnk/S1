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
        if (recordId && !this.model.get(recordId, { raw: true })) {
            return Promise.reject("SaveRecord: record no longer exists");
        }
        return this._super.apply(this, arguments);
    },
});

});
