pub fn total(amounts: &[u64]) -> u64 {
    amounts.iter().sum()
}

/// Rata-rata nominal, dibulatkan ke bawah.
pub fn average(amounts: &[u64]) -> u64 {
    let count = amounts.len() as u64;
    total(amounts) / count
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn total_menjumlahkan() {
        assert_eq!(total(&[1000, 2500]), 3500);
    }

    #[test]
    fn average_membulatkan_ke_bawah() {
        assert_eq!(average(&[1000, 2001]), 1500);
    }
}
