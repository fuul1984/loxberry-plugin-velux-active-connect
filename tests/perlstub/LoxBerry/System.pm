package LoxBerry::System;
use strict; use warnings; use Exporter 'import';
our @EXPORT=qw($lbpconfigdir $lbpdatadir $lbplogdir $lbpbindir $lbptemplatedir);
our ($lbpconfigdir,$lbpdatadir,$lbplogdir,$lbpbindir,$lbptemplatedir);
$lbpconfigdir=$ENV{TEST_CFG};$lbpdatadir=$ENV{TEST_DATA};$lbplogdir=$ENV{TEST_LOG};$lbpbindir=$ENV{TEST_BIN};$lbptemplatedir=$ENV{TEST_TEMPLATES};
1;
