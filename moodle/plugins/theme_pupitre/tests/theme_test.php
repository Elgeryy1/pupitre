<?php
// This file is part of Moodle - http://moodle.org/
//
// Moodle is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.
//
// Moodle is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
// GNU General Public License for more details.
//
// You should have received a copy of the GNU General Public License
// along with Moodle.  If not, see <http://www.gnu.org/licenses/>.

namespace theme_pupitre;

/**
 * Tests of the theme.
 *
 * @package    theme_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
#[\PHPUnit\Framework\Attributes\CoversFunction('theme_pupitre_get_pre_scss')]
#[\PHPUnit\Framework\Attributes\CoversFunction('theme_pupitre_get_extra_scss')]
final class theme_test extends \advanced_testcase {
    public function test_styles_compile(): void {
        $this->resetAfterTest();
        set_config('brandcolor', '#123456', 'theme_pupitre');
        $theme = \theme_config::load('pupitre');
        $this->assertSame([], $theme->yuicssmodules);
        $css = $theme->get_css_content();
        $this->assertStringContainsString('.theme-pupitre-hero', $css);
        $this->assertStringContainsString('#123456', $css);
    }
}
