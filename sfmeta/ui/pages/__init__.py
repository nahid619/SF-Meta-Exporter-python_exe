from .backup import BackupPage
from .compare import ComparePage
from .downloads import AttachmentPage, FilesPage
from .exports import MetadataPage, PermissionsPage, PicklistPage
from .home import HomePage
from .org import AutomationPage, ChangesPage, HealthPage
from .package_xml import PackagePage
from .reports import ReportsPage
from .soql import SoqlPage
from .switch import SwitchPage

PAGES = {
    "home": HomePage, "picklist": PicklistPage, "metadata": MetadataPage, "reports": ReportsPage, "permissions": PermissionsPage, "soql": SoqlPage, "files": FilesPage,
    "attachment": AttachmentPage, "backup": BackupPage, "automation": AutomationPage, "switch": SwitchPage, "health": HealthPage, "changes": ChangesPage, "package-xml": PackagePage, "compare": ComparePage,
}
