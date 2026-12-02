"""
New permission modules were split out of old ones. Copy each user's old
flags so nobody loses access they already had:

    PURCHASE   <- PRODUCT   (suppliers & purchases used PRODUCT)
    PRODUCTION <- STOCK     (issues, returns, production used STOCK)
    EXPENSE    <- REPORT    (expenses used REPORT)
    PRODUCT    |= STOCK     (product list/create used STOCK)
"""

from django.db import migrations

FLAGS = ('can_view', 'can_add', 'can_edit', 'can_delete')

COPIES = (
    ('PURCHASE', 'PRODUCT'),
    ('PRODUCTION', 'STOCK'),
    ('EXPENSE', 'REPORT'),
)


def split(apps, schema_editor):

    Perm = apps.get_model('accounts', 'ModulePermission')

    by_user = {}
    for p in Perm.objects.all():
        by_user.setdefault(p.user_id, {})[p.module] = p

    for user_id, perms in by_user.items():

        for new, old in COPIES:
            source = perms.get(old)
            if source and new not in perms:
                Perm.objects.create(
                    user_id=user_id,
                    module=new,
                    **{f: getattr(source, f) for f in FLAGS}
                )

        stock = perms.get('STOCK')
        if stock:
            product = perms.get('PRODUCT') or Perm(user_id=user_id, module='PRODUCT')
            for f in FLAGS:
                setattr(product, f, getattr(product, f) or getattr(stock, f))
            product.save()


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0003_alter_modulepermission_module_permissionlog'),
    ]

    operations = [
        migrations.RunPython(split, migrations.RunPython.noop),
    ]
