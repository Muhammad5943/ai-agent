use std::collections::HashMap;
use std::io::Read;
use std::process::ExitCode;

const USAGE: &str = "pemakaian: rekap <file|-> [--bulan YYYY-MM] [--top N]";

struct Args {
    source: String,
    month: Option<String>,
    top: Option<usize>,
}

fn valid_month(m: &str) -> bool {
    let b = m.as_bytes();
    b.len() == 7
        && b[4] == b'-'
        && m[..4].bytes().all(|c| c.is_ascii_digit())
        && matches!(m[5..].parse::<u32>(), Ok(1..=12))
        && m[5..].bytes().all(|c| c.is_ascii_digit())
}

fn parse_args(raw: &[String]) -> Result<Args, String> {
    let (mut source, mut month, mut top) = (None, None, None);
    let mut it = raw.iter();
    while let Some(a) = it.next() {
        match a.as_str() {
            "--bulan" => {
                let v = it.next().ok_or("--bulan butuh nilai YYYY-MM")?;
                if !valid_month(v) {
                    return Err(format!("--bulan tidak valid: {v}"));
                }
                month = Some(v.clone());
            }
            "--top" => {
                let v = it.next().ok_or("--top butuh angka")?;
                match v.parse::<usize>() {
                    Ok(n) if n > 0 => top = Some(n),
                    _ => return Err(format!("--top harus bilangan bulat positif: {v}")),
                }
            }
            s if s.starts_with("--") => return Err(format!("opsi tidak dikenal: {s}")),
            s => {
                if source.is_some() {
                    return Err(format!("file disebut lebih dari sekali: {s}"));
                }
                source = Some(s.to_string());
            }
        }
    }
    let source = source.ok_or("file belum disebut")?;
    Ok(Args { source, month, top })
}

fn summarize(text: &str, month: Option<&str>) -> Result<Vec<(String, i64)>, String> {
    let mut totals: HashMap<String, i64> = HashMap::new();
    for (idx, line) in text.lines().enumerate().skip(1) {
        let no = idx + 1;
        if line.trim().is_empty() {
            continue;
        }
        let cols: Vec<&str> = line.split(',').map(str::trim).collect();
        let [date, cat, amount] = cols[..] else {
            return Err(format!("baris {no}: butuh 3 kolom"));
        };
        let amount: i64 = amount
            .parse()
            .map_err(|_| format!("baris {no}: nominal bukan bilangan bulat: {amount}"))?;
        if month.map_or(true, |m| date.starts_with(m)) {
            let t = totals.entry(cat.to_string()).or_insert(0);
            *t = t.checked_add(amount).ok_or(format!("baris {no}: total terlalu besar"))?;
        }
    }
    let mut out: Vec<(String, i64)> = totals.into_iter().collect();
    out.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
    Ok(out)
}

fn main() -> ExitCode {
    let raw: Vec<String> = std::env::args().skip(1).collect();
    let args = match parse_args(&raw) {
        Ok(a) => a,
        Err(e) => {
            eprintln!("error: {e}\n{USAGE}");
            return ExitCode::from(2);
        }
    };
    let text = if args.source == "-" {
        let mut s = String::new();
        std::io::stdin().read_to_string(&mut s).map(|_| s)
    } else {
        std::fs::read_to_string(&args.source)
    };
    let text = match text {
        Ok(t) => t,
        Err(e) => {
            eprintln!("error: tidak bisa membaca {}: {e}", args.source);
            return ExitCode::from(1);
        }
    };
    match summarize(&text, args.month.as_deref()) {
        Ok(rows) => {
            for (cat, total) in rows.into_iter().take(args.top.unwrap_or(usize::MAX)) {
                println!("{cat}\t{total}");
            }
            ExitCode::SUCCESS
        }
        Err(e) => {
            eprintln!("error: {e}");
            ExitCode::from(1)
        }
    }
}
