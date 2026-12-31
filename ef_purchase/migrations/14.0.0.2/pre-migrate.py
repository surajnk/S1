def migrate(cr, version):
    # customer_ref was renamed to vendor_ref. Its old values came from
    # product x_ExtReference, not from the vendor, so drop the column and let
    # post-migrate fill vendor_ref from the vendor's supplier info.
    cr.execute("ALTER TABLE purchase_order_line DROP COLUMN IF EXISTS customer_ref")
