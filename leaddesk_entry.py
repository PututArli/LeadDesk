from __future__ import annotations

import multiprocessing
import traceback

from leaddesk.main import cli


def main() -> None:
    print("====================================================================")
    print(" LeadDesk sedang berjalan di browser lokal.")
    print(" Biarkan jendela ini tetap terbuka selama memakai LeadDesk.")
    print(" Tutup jendela ini (atau tekan Ctrl+C) jika sudah selesai.")
    print("====================================================================")
    print()
    try:
        cli()
    except KeyboardInterrupt:
        print("\n[LeadDesk] Server dihentikan.")
    except Exception:
        print("\n[LeadDesk] Terjadi kendala saat menjalankan aplikasi:")
        traceback.print_exc()
        print("\nPastikan seluruh isi ZIP sudah diekstrak ke folder biasa (bukan dijalankan langsung dari dalam ZIP).")
        try:
            input("Tekan Enter untuk menutup jendela ini...")
        except EOFError:
            pass
        raise SystemExit(1)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
