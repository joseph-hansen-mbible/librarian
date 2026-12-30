import tkinter as tk
from tkinter import ttk
from pathlib import Path
import re
from weakref import ref

from gui.methods.Appearance import PALETTES

class Filters:    
    @staticmethod
    def checklist_tooltip_text(metadata):
        if not isinstance(metadata, dict):
            return None
        checklist = metadata.get("checklist", {})
        if not isinstance(checklist, dict):
            return None
        outstanding = [
            str(item)
            for item, checked in checklist.items()
            if checked is not True
        ]
        if not outstanding:
            return None
        return "Outstanding checklist items:\n" + "\n".join(
            f"- {item}" for item in outstanding
        )

    @staticmethod
    def bind_checklist_tooltip(ref, treeview):
        ref._checklist_tooltip_after_id = None
        ref._checklist_tooltip_target = None
        ref._checklist_tooltip_window = None
        treeview.bind(
            "<Motion>",
            lambda event: Filters._on_checklist_motion(ref, treeview, event),
            add="+",
        )
        treeview.bind(
            "<Leave>",
            lambda _event: Filters._cancel_checklist_tooltip(ref),
            add="+",
        )
        treeview.bind(
            "<Button-1>",
            lambda _event: Filters._cancel_checklist_tooltip(ref),
            add="+",
        )

    @staticmethod
    def _on_checklist_motion(ref, treeview, event):
        if (
            treeview.identify_region(event.x, event.y) != "cell"
            or treeview.identify_column(event.x) != "#6"
        ):
            Filters._cancel_checklist_tooltip(ref)
            return
        item = treeview.identify_row(event.y)
        metadata = getattr(ref, "all_files_metadata", {}).get(item, {})
        text = Filters.checklist_tooltip_text(metadata)
        if not text:
            Filters._cancel_checklist_tooltip(ref)
            return
        target = (item, text)
        if target == ref._checklist_tooltip_target:
            return
        Filters._cancel_checklist_tooltip(ref)
        ref._checklist_tooltip_target = target
        x = event.x_root + 12
        y = event.y_root + 18
        ref._checklist_tooltip_after_id = treeview.after(
            500,
            lambda: Filters._show_checklist_tooltip(
                ref,
                treeview,
                target,
                text,
                x,
                y,
            ),
        )

    @staticmethod
    def _show_checklist_tooltip(ref, treeview, target, text, x, y):
        if ref._checklist_tooltip_target != target:
            return
        ref._checklist_tooltip_after_id = None
        tooltip = tk.Toplevel(treeview)
        tooltip.wm_overrideredirect(True)
        colors = PALETTES[getattr(ref, "_appearance_theme", "dark")]
        label = tk.Label(
            tooltip,
            text=text,
            justify="left",
            anchor="w",
            wraplength=420,
            padx=8,
            pady=6,
            background=colors["field"],
            foreground=colors["foreground"],
            relief="solid",
            borderwidth=1,
        )
        label._fossa_checklist_tooltip = True
        label.pack()
        tooltip.wm_geometry(f"+{x}+{y}")
        ref._checklist_tooltip_window = tooltip

    @staticmethod
    def _cancel_checklist_tooltip(ref):
        after_id = getattr(ref, "_checklist_tooltip_after_id", None)
        if after_id is not None:
            try:
                ref.locks_treeview.after_cancel(after_id)
            except tk.TclError:
                pass
        ref._checklist_tooltip_after_id = None
        ref._checklist_tooltip_target = None
        tooltip = getattr(ref, "_checklist_tooltip_window", None)
        if tooltip is not None:
            try:
                if tooltip.winfo_exists():
                    tooltip.destroy()
            except tk.TclError:
                pass
        ref._checklist_tooltip_window = None

    @staticmethod
    def sort_treeview(ref, treeview, column, reverse, item_ids=None, filter_callback=None):
        items = [(treeview.set(item, column), item) for item in treeview.get_children("")]
        items.sort(
            key=lambda pair: str(pair[0]).casefold(),
            reverse=reverse,
        )
        for index, (_, item) in enumerate(items):
            treeview.move(item, "", index)
        if item_ids is not None:
            item_ids[:] = [item for _, item in items]
        if filter_callback is not None:
            filter_callback(ref)
        treeview.heading(
            column,
            command=lambda _column=column: Filters.sort_treeview(
                ref,
                treeview,
                _column,
                not reverse,
                item_ids,
                filter_callback,
            ),
        )
        
    @staticmethod
    def filter_mine_only_recents(ref):
        treeview = ref.recent_files_treeview
        mine_only_filter = getattr(ref, "recent_files_mine_only", None)
        mine_only = mine_only_filter.get() if mine_only_filter is not None else False
        previously_detached = ref.recent_files_detached_item_ids.copy()
        visible_items = set(treeview.get_children(""))
        all_items = previously_detached | visible_items
        ref.recent_files_detached_item_ids.clear()
        
        for item in ref.recent_files_item_ids:
            if item not in all_items:
                continue
            
            # owner = getattr(ref, "recent_file_checkout_owners", {}).get(item) This is wrong- it only looks at checkout
            # look at actual row value for Artist
            values = treeview.item(item, "values")
            owner = values[1] if len(values) > 2 else None

            matches_mine_only = not mine_only or owner == ref.selected_who
            if matches_mine_only:
                if item in previously_detached:
                    treeview.reattach(item, "", "end")
                else:
                    treeview.move(item, "", "end")
            else:
                if item not in previously_detached:
                    treeview.detach(item)
                ref.recent_files_detached_item_ids.add(item)
            

    @staticmethod
    def filter_all_files_treeview(ref):
        treeview = ref.locks_treeview
        query = ref.all_files_filter_var.get().casefold()
        type_filter = getattr(
            ref,
            "all_files_type_filter_var",
            None,
        )
        selected_type = type_filter.get() if type_filter is not None else "All types"
        latest_only_var = getattr(ref, "all_files_latest_only_var", None)
        latest_only = (
            latest_only_var.get() if latest_only_var is not None else False
        )
        latest_items = set()
        if latest_only:
            latest_by_family = {}
            for item in ref.all_files_item_ids:
                filepath = getattr(ref, "all_files_paths", {}).get(item)
                if not filepath:
                    latest_items.add(item)
                    continue
                path = Path(filepath)
                match = re.match(
                    r"^(?P<prefix>.*)_(?P<version>\d+)(?P<extension>\.blend)$",
                    path.name,
                    re.IGNORECASE,
                )
                if match is None:
                    latest_items.add(item)
                    continue
                family = (
                    str(path.parent).casefold(),
                    match.group("prefix").casefold(),
                    match.group("extension").casefold(),
                )
                candidate = (
                    int(match.group("version")),
                    filepath.casefold(),
                    item,
                )
                current = latest_by_family.get(family)
                if current is None or candidate[:2] > current[:2]:
                    latest_by_family[family] = candidate
            latest_items.update(
                candidate[2] for candidate in latest_by_family.values()
            ) 
            
        previously_detached = ref.all_files_detached_item_ids.copy()
        visible_items = set(treeview.get_children(""))
        all_items = previously_detached | visible_items
        ref.all_files_detached_item_ids.clear()

        for item in ref.all_files_item_ids:
            if item not in all_items:
                continue

            values = treeview.item(item, "values")
            matches = not query or query in " ".join(str(value) for value in values).casefold()
            matches_type = selected_type == "All types" or (
                len(values) > 3 and values[3] == selected_type
            )
            matches_latest = not latest_only or item in latest_items
            if matches and matches_type and matches_latest:
                if item in previously_detached:
                    treeview.reattach(item, "", "end")
                else:
                    treeview.move(item, "", "end")
            else:
                if item not in previously_detached:
                    treeview.detach(item)
                    ref.all_files_detached_item_ids.add(item)
            
            no_wip_for_ssot_var = getattr(ref, "no_wip_for_ssot_var", None)
            no_wip_for_ssot = (
                no_wip_for_ssot_var.get() if no_wip_for_ssot_var is not None else False
            )
            if no_wip_for_ssot and len(values) > 4:
                if values[4] == "2/2 ✓":
                    if item not in previously_detached:
                        treeview.detach(item)
                        ref.all_files_detached_item_ids.add(item)

    @staticmethod
    def sort_all_files_treeview(ref, column, reverse):
        treeview = ref.locks_treeview

        # Restore filtered rows so sorting always applies to the complete table.
        attached_items = set(treeview.get_children(""))
        for item in ref.all_files_item_ids:
            if item not in attached_items:
                treeview.reattach(item, "", "end")
        ref.all_files_detached_item_ids.clear()

        items = [
            (
                treeview.set(item, column),
                getattr(ref, "all_files_paths", {}).get(item, "").casefold(),
                item,
            )
            for item in treeview.get_children("")
        ]
        items.sort(reverse=reverse)
        for index, (_, _, item) in enumerate(items):
            treeview.move(item, "", index)

        ref.all_files_item_ids[:] = [item for _, _, item in items]
        Filters.filter_all_files_treeview(ref)
        treeview.heading(
            column,
            command=lambda _column=column: Filters.sort_all_files_treeview(
                ref, _column, not reverse
            ),
        )