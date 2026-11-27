<?php

/*
| Peta izin per role: setiap role MEWARISI izin role yang ada di daftarnya.
| Contoh: admin mewarisi izin staff dan viewer, jadi admin boleh melakukan apa pun
| yang boleh dilakukan staff.
*/

return [
    'grants' => [
        'admin'  => ['admin', 'staff', 'viewer'],
        'staff'  => ['staff', 'viewer'],
        'viewer' => ['viewer'],
    ],
];
