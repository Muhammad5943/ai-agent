---
name: design-patterns
description: Panduan pemilihan dan penerapan Design Patterns lintas bahasa (Python, JS/TS, PHP, Go, Rust, Dart)
triggers: design pattern, pattern, factory, builder, singleton, strategy, observer, adapter, decorator, repository, dependency injection, solid, arsitektur, clean architecture, refactor pattern
always: false
---

Design Patterns adalah solusi teruji untuk masalah umum dalam desain perangkat lunak. Gunakan pattern untuk meningkatkan keterbacaan, keterujian (*testability*), dan pemeliharaan kode — bukan untuk menambah kompleksitas yang tidak perlu.

## 1. Pemilihan Pattern Berdasarkan Masalah

| Masalah Arsitektural | Pattern Terbaik | Kapan Digunakan |
|---|---|---|
| Pembuatan objek kompleks atau bertingkat | **Factory / Builder** | Saat pembuatan objek butuh banyak langkah atau kondisi variatif. |
| Perilaku algoritma yang fleksibel / dapat ditukar | **Strategy** | Mengganti algoritma (mis. provider LLM, payment gateway, kompresi) tanpa merubah logika utama. |
| Komunikasi event / penyiaran perubahan state | **Observer / Event Listener** | Decoupling antara penghasil event (emitter) dan pemrosesnya (listener). |
| Menghubungkan 2 interface yang berbeda | **Adapter / Wrapper** | Menyamakan API library pihak ketiga dengan kontrak internal aplikasi. |
| Penambahan kemampuan objek secara dinamis | **Decorator** | Menambah fitur (logging, caching, validasi) tanpa merubah class asli. |
| Abstraksi akses data dari logika bisnis | **Repository** | Memisahkan query database/I/O dari domain model. |

---

## 2. Contoh Penerapan Lintas Bahasa

### A. Strategy Pattern (Perilaku yang dapat diganti)

- **Python**:
  ```python
  from typing import Protocol

  class PaymentStrategy(Protocol):
      def pay(self, amount: float) -> bool: ...

  class CreditCardPayment:
      def pay(self, amount: float) -> bool:
          print(f"Paying {amount} via Credit Card")
          return True

  class PaymentProcessor:
      def __init__(self, strategy: PaymentStrategy):
          self.strategy = strategy
      def execute(self, amount: float):
          return self.strategy.pay(amount)
  ```

- **TypeScript / JavaScript**:
  ```typescript
  interface PaymentStrategy {
      pay(amount: number): boolean;
  }

  class PayPalPayment implements PaymentStrategy {
      pay(amount: number): boolean {
          console.log(`Paying ${amount} via PayPal`);
          return true;
      }
  }

  class PaymentProcessor {
      constructor(private strategy: PaymentStrategy) {}
      execute(amount: number) {
          return self.strategy.pay(amount);
      }
  }
  ```

- **Go**:
  ```go
  type PaymentStrategy interface {
      Pay(amount float64) bool
  }

  type BankTransfer struct{}
  func (b *BankTransfer) Pay(amount float64) bool {
      fmt.Printf("Paying %.2f via Bank Transfer\n", amount)
      return true
  }

  type PaymentProcessor struct {
      Strategy PaymentStrategy
  }
  ```

- **PHP**:
  ```php
  interface PaymentStrategy {
      public function pay(float $amount): bool;
  }

  class StripePayment implements PaymentStrategy {
      public function pay(float $amount): bool {
          return true;
      }
  }
  ```

- **Rust**:
  ```rust
  pub trait PaymentStrategy {
      fn pay(&self, amount: f64) -> bool;
  }

  pub struct CryptoPayment;
  impl PaymentStrategy for CryptoPayment {
      fn pay(&self, amount: f64) -> bool {
          println!("Paying {} via Crypto", amount);
          true
      }
  }
  ```

- **Dart**:
  ```dart
  abstract class PaymentStrategy {
    bool pay(double amount);
  }

  class EWalletPayment implements PaymentStrategy {
    @override
    bool pay(double amount) => true;
  }
  ```

---

### B. Factory Pattern (Pembuatan Objek Terabstraksi)

Gunakan Factory ketika instansiasi membutuhkan keputusan dinamis berdasarkan parameter atau environment:

- **Go Idiomatic Factory**: `func NewService(cfg Config) (Service, error)`
- **TypeScript**: `class ProviderFactory { static create(type: string): LLMProvider }`
- **Dart / Flutter**: `factory Service.fromMap(Map<String, dynamic> map)`

---

## 3. Anti-Pattern & Aturan Abstraksi Pragmatis

1. **Rule of Three**: Jangan membuat interface / abstraksi jika baru ada 1 implementasi konkret. Tunggu hingga pola berulang 3 kali sebelum mengekstrak abstraksi.
2. **Hindari God Object / God Class**: Class yang menangani database, HTTP server, dan UI sekaligus wajib dipecah (*Single Responsibility*).
3. **Avoid Anemic Domain Model**: Objek data yang hanya berisi getter/setter tanpa validasi atau logika domain.
