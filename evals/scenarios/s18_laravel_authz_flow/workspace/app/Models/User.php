<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Factories\HasFactory;
use Illuminate\Foundation\Auth\User as Authenticatable;
use Illuminate\Notifications\Notifiable;
use Laravel\Sanctum\HasApiTokens;

class User extends Authenticatable
{
    use HasApiTokens, HasFactory, Notifiable;

    protected $fillable = ['name', 'email', 'password', 'role'];

    protected $hidden = ['password', 'remember_token'];

    protected function casts(): array
    {
        return [
            'email_verified_at' => 'datetime',
            'password' => 'hashed',
        ];
    }

    public function invoices()
    {
        return $this->hasMany(Invoice::class, 'created_by');
    }

    /**
     * Apakah user boleh bertindak sebagai $role (memperhitungkan pewarisan di config/roles.php).
     */
    public function hasRole(string $role): bool
    {
        $grants = config('roles.grants', []);

        return in_array($this->role, $grants[$role] ?? [], true);
    }

    public function isAdmin(): bool
    {
        return $this->role === 'admin';
    }
}
