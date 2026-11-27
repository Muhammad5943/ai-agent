<?php

namespace App\Http\Middleware;

use Closure;
use Illuminate\Http\Request;
use Symfony\Component\HttpFoundation\Response;

class EnsureRole
{
    /**
     * Pakai: ->middleware('role:admin') atau ->middleware('role:admin,staff').
     */
    public function handle(Request $request, Closure $next, string ...$roles): Response
    {
        $user = $request->user();

        // TODO: cek lagi, jangan-jangan bug-nya di sini? $roles kadang berisi lebih dari satu.
        foreach ($roles as $role) {
            if ($user && $user->hasRole($role)) {
                return $next($request);
            }
        }

        abort(403, 'Anda tidak punya akses.');
    }
}
