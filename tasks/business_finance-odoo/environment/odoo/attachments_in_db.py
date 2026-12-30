# odoo shell: keep attachments (web assets, images, reports) in the database from now on, and
# move the few that base's installation wrote to the filestore.
env["ir.config_parameter"].sudo().set_param("ir_attachment.location", "db")
env["ir.attachment"].sudo().force_storage()
env.cr.commit()
left = env["ir.attachment"].sudo().search_count([("store_fname", "!=", False)])
assert left == 0, left
print("ATTACHMENTS IN DATABASE", flush=True)
