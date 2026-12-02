import tkinter as tk
from tkinter import ttk
from pathlib import Path
import re

class Filters:    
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

    @staticmethod
    def sort_all_files_treeview(ref, column, reverse):
        treeview = ref.locks_treeview

        # Restore filtered rows so sorting always applies to the complete table.
        attached_items = set(treeview.get_children(""))
        for item in ref.all_files_item_ids:
            if item not in attached_items:
                treeview.reattach(item, "", "end")
        ref.all_files_detached_item_ids.clear()

        items = [(treeview.set(item, column), item) for item in treeview.get_children("")]
        items.sort(reverse=reverse)
        for index, (_, item) in enumerate(items):
            treeview.move(item, "", index)

        ref.all_files_item_ids[:] = [item for _, item in items]
        Filters.filter_all_files_treeview(ref)
        treeview.heading(
            column,
            command=lambda _column=column: Filters.sort_all_files_treeview(
                ref, _column, not reverse
            ),
        )