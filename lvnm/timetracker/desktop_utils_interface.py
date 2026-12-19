from abc import ABC, abstractmethod

class DesktopUtilsInterface(ABC):
    # False for gamescope sessions, where window IDs are game PIDs
    has_window_list = True

    @abstractmethod
    def get_all_window_ids(self): pass

    @abstractmethod
    def get_window_name(self, wid): pass

    @abstractmethod
    def get_window_pid(self, wid): pass

    @abstractmethod
    def get_active_window_id(self): pass

    @abstractmethod
    def find_window_by_pid(self, target_pid, target_process_path): pass

