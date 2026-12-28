"""Choosing a sign-off from its menu, for the journeys that need one.

The researcher's sign-off is a button that opens a menu of three
choices (ruling, 2026-12-27). A click on the row once stepped the
sign-off through passed, failed and error, so a journey that wanted
"Untested" clicked until the badge said so. Journeys now say what they
want by name, as a researcher does.
"""

__all__ = [
    "DICT_MENU_ITEM_FOR_BADGE",
    "S_OPEN_MENU_ITEM",
    "fnChooseFromTheSignOffMenu",
    "fnOpenTheSignOffMenu",
]

S_OPEN_MENU_ITEM = "#rowOverflowMenu:not([hidden]) .picklist-item"

# The badge a journey waits for, and the menu item that produces it.
DICT_MENU_ITEM_FOR_BADGE = {
    "Passed": "Sign off",
    "Failed": "Mark failed",
    "Untested": "Clear sign-off",
}


def fnOpenTheSignOffMenu(pageDashboard, sRowSelector):
    """Click the sign-off button of a row and wait for its menu."""
    pageDashboard.click(sRowSelector + " .sign-off-button")
    pageDashboard.wait_for_selector(S_OPEN_MENU_ITEM, timeout=10000)


def fnChooseFromTheSignOffMenu(pageDashboard, sRowSelector, sBadgeLabel):
    """Choose the item that gives this badge, and wait for the badge."""
    fnOpenTheSignOffMenu(pageDashboard, sRowSelector)
    pageDashboard.click(
        S_OPEN_MENU_ITEM
        + f':has-text("{DICT_MENU_ITEM_FOR_BADGE[sBadgeLabel]}")')
    pageDashboard.wait_for_selector(
        sRowSelector + f' .verification-badge:has-text("{sBadgeLabel}")',
        timeout=15000)
