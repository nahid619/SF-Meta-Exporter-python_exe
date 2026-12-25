"""Every tool of the app, in one place: the menu, the dashboard, the login page and the page titles read this."""

GROUPS = [
    ("Export", [
        ("picklist", "list", "Picklists", "All picklist fields and their values.",
         ["You get every picklist field of the chosen objects, with active and inactive values.",
          "Inactive values need the \"View Setup and Configuration\" permission. Without it you only get the active ones, and the app tells you."]),
        ("metadata", "fields", "Fields and Metadata", "Fields, layouts, record types and where fields are used.",
         ["You get one line per field: type, length, formula, required, Track History and more.",
          "Where a field is used is a guide, not a proof. The file lists what was checked. \"Nothing found\" does not mean that a field is safe to delete."]),
        ("reports", "chart", "Reports", "Many reports at once, as Excel or CSV.",
         ["Excel files look like the export from Salesforce. CSV files have one line per row.",
          "Most paid orgs now ask for an identity check when a person exports a report on the website. Then the app uses Salesforce's Reports API, which gives 2,000 rows per report. "
          "For longer reports you also get the Excel file, and the app tells you when a report was cut."]),
        ("permissions", "key", "Permissions", "Who can read and change what.",
         ["You get the object permissions of all profiles, permission sets and permission set groups. If you want, also the permissions of each field.",
          "Sharing rules and role access are not included. They decide which records a user sees."]),
    ]),
    ("Data", [
        ("soql", "code", "SOQL Runner", "Run a query, sort the result, save it.",
         ["Every query that Salesforce accepts works here. Only reading is possible.",
          "Ctrl + Enter runs the query. Ctrl + Space shows the fields that fit what you are typing."]),
        ("files", "folder", "Files", "Download Salesforce Files.",
         ["You get the files that are linked to the chosen objects, or all files that you can see. They are saved in the folder \"Documents\", with a CSV for Data Loader beside it.",
          "Stop keeps the files that are already finished."]),
        ("attachment", "clip", "Attachments", "Download the old Attachments.",
         ["Attachments are the older kind of files in Salesforce. Newer orgs mostly use Files.",
          "They are saved in the folder \"Attachments\", with a CSV beside it that lists every attachment and its record."]),
        ("backup", "save", "Backup and Restore", "Save records, and put them back.",
         ["A backup has the records of the chosen objects that you can see. It has no files and no settings. The web version can read the same ZIP.",
          "A restore always makes new records. It never changes or deletes existing ones. The preview shows what will happen first."]),
    ]),
    ("Automation", [
        ("automation", "flow", "Automation List", "Everything that runs by itself, per object.",
         ["You see flows, triggers, validation rules, workflow rules and more, in the order in which Salesforce runs them.",
          "Two items of the same kind, like two triggers on one object, have no fixed order. Escalation and entitlement rules are not in the list."]),
        ("switch", "power", "SF Switch", "Turn rules, flows and triggers on or off.",
         ["You choose first. Nothing changes until you confirm the list of changes.",
          "Apex triggers are changed with a deployment. In production Salesforce runs your tests first, so this can take several minutes and fails when a test fails.",
          "Items from installed packages cannot always be changed."]),
    ]),
    ("Org", [
        ("health", "heart", "Org Health", "Old versions, test coverage, limits.",
         ["The checks only read. Nothing in your org is changed.",
          "The test coverage comes from the last time your tests ran. Items of installed packages are not counted."]),
        ("changes", "clock", "Setup Changes", "Who changed what in Setup.",
         ["Salesforce keeps these changes for about 180 days.", "You need permission to see the Setup Audit Trail."]),
        ("package-xml", "box", "package.xml Maker", "Choose items, get the file for a deployment.",
         ["Choose a type on the left, then its items. The file is made while you choose.",
          "\"All of this type\" writes a star. Salesforce does not accept a star for reports, dashboards, documents and email templates, and it leaves out standard objects."]),
        ("compare", "compare", "Compare Orgs", "The differences between two orgs.",
         ["You log in to a second org on this page. Your first login stays as it is.",
          "Compared are fields, picklist values, record types, validation rules, triggers and record-triggered flows. For flows only the name, state and trigger are compared, not the steps inside.",
          "Both users need the same permissions. A field that one user cannot see looks like a missing field."]),
    ]),
]

TOOLS = {tool[0]: {"id": tool[0], "icon": tool[1], "name": tool[2], "short": tool[3], "about": tool[4], "group": group} for group, tools in GROUPS for tool in tools}
