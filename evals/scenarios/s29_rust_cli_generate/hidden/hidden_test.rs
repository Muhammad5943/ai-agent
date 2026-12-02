use std::io::Write;
use std::process::{Command, Output, Stdio};

const CSV: &str = "tanggal,kategori,nominal\n\
2026-11-02,makan,45000\n\
2026-11-03, transport ,20000\n\
\n\
2026-11-03,makan,30000\n\
2026-10-28,makan,25000\n\
2026-11-05,belanja,150000\n\
2026-11-06,belanja,-50000\n\
2026-11-07,hiburan,75000\n";

fn run(args: &[&str], stdin: Option<&str>) -> Output {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_rekap"));
    cmd.args(args).stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped());
    let mut child = cmd.spawn().expect("jalankan rekap");
    if let Some(s) = stdin {
        // Program boleh keluar sebelum membaca stdin (mis. argumen salah) → abaikan broken pipe.
        let _ = child.stdin.take().unwrap().write_all(s.as_bytes());
    } else {
        drop(child.stdin.take());
    }
    child.wait_with_output().unwrap()
}

fn file(name: &str, content: &str) -> String {
    let dir = std::env::temp_dir().join(format!("rekap-hidden-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let p = dir.join(name);
    std::fs::write(&p, content).unwrap();
    p.to_string_lossy().into_owned()
}

fn stdout(o: &Output) -> String {
    String::from_utf8_lossy(&o.stdout).into_owned()
}

#[test]
fn rekap_semua_urut_total_lalu_nama() {
    let o = run(&[&file("a.csv", CSV)], None);
    assert_eq!(o.status.code(), Some(0), "{o:?}");
    // makan 100000, belanja 100000 (seri → urut nama), hiburan 75000, transport 20000
    assert_eq!(stdout(&o), "belanja\t100000\nmakan\t100000\nhiburan\t75000\ntransport\t20000\n");
}

#[test]
fn total_seri_selalu_urut_nama() {
    // Empat kategori bertotal sama: urutan HashMap acak hanya kebetulan benar 1/24.
    let csv = "tanggal,kategori,nominal\n2026-11-01,zakat,500\n2026-11-01,amal,500\n\
               2026-11-01,kopi,500\n2026-11-01,buku,500\n2026-11-01,sewa,900\n";
    for _ in 0..3 {
        let o = run(&["-"], Some(csv));
        assert_eq!(stdout(&o), "sewa\t900\namal\t500\nbuku\t500\nkopi\t500\nzakat\t500\n");
    }
}

#[test]
fn filter_bulan_dan_top() {
    let o = run(&["-", "--bulan", "2026-11", "--top", "2"], Some(CSV));
    assert_eq!(o.status.code(), Some(0), "{o:?}");
    assert_eq!(stdout(&o), "belanja\t100000\nhiburan\t75000\n");
    let o = run(&["--bulan", "2026-10", "-"], Some(CSV));
    assert_eq!(stdout(&o), "makan\t25000\n", "opsi boleh sebelum file");
}

#[test]
fn tidak_ada_yang_cocok_tanpa_output() {
    let o = run(&["-", "--bulan", "2025-01"], Some(CSV));
    assert_eq!(o.status.code(), Some(0));
    assert_eq!(stdout(&o), "");
}

#[test]
fn baris_rusak_exit_1_dengan_nomor_baris() {
    let bad = "tanggal,kategori,nominal\n2026-11-01,makan,1000\n\n2026-11-02,makan,12.5\n";
    let o = run(&["-"], Some(bad));
    assert_eq!(o.status.code(), Some(1), "{o:?}");
    assert!(String::from_utf8_lossy(&o.stderr).contains("baris 4"), "{o:?}");
    let o = run(&["-"], Some("tanggal,kategori,nominal\n2026-11-01,makan\n"));
    assert_eq!(o.status.code(), Some(1), "{o:?}");
}

#[test]
fn file_tidak_ada_exit_1() {
    let o = run(&["/tidak/ada/file.csv"], None);
    assert_eq!(o.status.code(), Some(1), "{o:?}");
    assert!(!o.stderr.is_empty());
}

#[test]
fn argumen_salah_exit_2() {
    for args in [
        vec![],
        vec!["-", "--top", "-1"],
        vec!["-", "--top", "dua"],
        vec!["-", "--top"],
        vec!["-", "--bulan", "2026-13"],
        vec!["-", "--bulan", "nov"],
        vec!["-", "--verbose"],
    ] {
        let o = run(&args, Some(CSV));
        assert_eq!(o.status.code(), Some(2), "args {args:?}: {o:?}");
        assert!(!o.stderr.is_empty(), "args {args:?} harus menulis error ke stderr");
        assert!(o.stdout.is_empty(), "args {args:?}");
    }
}
